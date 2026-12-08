# Veritas Wall — Architecture

## Overview

```
┌──────────────────────────┐          ┌───────────────────────────────────┐
│  React SPA (:5173)       │  /api/*  │  FastAPI (:8000)                  │
│  React Router pages      │─────────▶│  middleware: size → origin →      │
│  SessionContext (cookie) │  proxy   │  security headers                 │
│  @simplewebauthn browser │          │  routers: auth · posts · reactions│
└──────────────────────────┘          │  guard (regex→NER→toxicity)       │
         ▲  HttpOnly cookie           │  embeddings (all-MiniLM-L6-v2)    │
         └────────────────────────────┴───────────────┬───────────────────┘
                                                      ▼
                                        SQLite (SQLAlchemy 2.x, WAL)
```

Both services share one origin in development (Vite proxies `/api` to
`:8000`), so the session cookie stays first-party and the CSRF origin check
has a single allowed value.

## Request pipeline (`backend/app/main.py`)

1. **Body-size limit** — rejects > `MAX_REQUEST_BYTES` (1 MiB default) before parsing.
2. **CSRF origin check** — unsafe methods with an `Origin` header must match
   `ALLOWED_ORIGIN` (403 `csrf_origin_rejected`). Defense relies on
   SameSite=Lax + origin validation (no double-submit token).
3. **Security headers** — CSP `default-src 'self'` (no inline scripts),
   `X-Content-Type-Options`, `Referrer-Policy`, frame denial.
4. **Route handler** → 5. **Exception handlers** that preserve headers
   (e.g. `Retry-After` on 429 survives error serialization).
6. **Lifespan maintenance** — on startup, purges access logs older than the
   retention window.

## Data model (`backend/app/models.py`)

| Table | Purpose | Notable columns |
|---|---|---|
| `users` | accounts keyed by pseudonym | `blind_uid` (PK, 64-hex), `credential_id`, `public_key` (bytes), `role`, `sign_count` |
| `invite_codes` | single-use registration grants | `code_hash` (PK, SHA-256), `role`, `used` — **no FK to users** |
| `posts` | lessons | UUID PK, taxonomy, `embedding` (BLOB float32×384), `owner_blind_uid` |
| `reactions` | one row per (user, post) | unique `(post_id, blind_uid)`; `stars`, `me_too`, `helpful` |
| `webauthn_challenges` | ceremony state | `ceremony_id` PK, `kind`, `challenge`, `expires_at` |
| `access_logs` | security events | `event_type`, `ip`, `created_at` — **no FKs at all** |

Posts and reactions are addressed to `blind_uid`, never to `credential_id`:
content tables literally cannot be joined to authenticator material without
the peppered HMAC key.

## Authentication flow

### Registration (invite + attestation)

1. `POST /api/auth/register/options` — rate-limited; the invite is
   **validated but not consumed** (role must match). Challenge row inserted
   (kind=`registration`, 5-minute TTL); ceremony id returned in body + cookie.
2. Browser: `navigator.credentials.create({publicKey})` —
   `resident_key: REQUIRED` so credentials are discoverable (usernameless).
3. `POST /api/auth/register/verify` —
   - **consume challenge atomically first** (burn-on-use; replay ⇒ 422)
   - `verify_registration_response` (origin, RP ID, attestation signature)
   - duplicate credential ⇒ 409 without consuming the invite
   - one transaction: consume invite (`UPDATE … WHERE used=false`) + insert
     user + insert post-free session — **any failure rolls everything back**
   - `Blind_UID = HMAC-SHA256(PEPPER, canonical COSE public-key bytes)`,
     signed session cookie issued.

### Login (usernameless assertion)

1. `POST /api/auth/login/options` → challenge row (kind=`login`).
2. Browser: `navigator.credentials.get({publicKey})` — the device picks the
   credential; the server resolves the user from the credential id.
3. `POST /api/auth/login/verify` — challenge burn, signature + RP ID/origin
   verification, sign-count update (regression ⇒ 401), session issued.
   Failures return a **generic** `invalid_passkey` — no credential probing.

### Session

`itsdangerous` TimestampSigner token in an HttpOnly, SameSite=Lax cookie
(`Secure` when `COOKIE_SECURE=true`). TTL from `SESSION_TTL_MINUTES`;
stateless verification, no server session table. The DB stays the source of
truth for accounts, so deleting a user invalidates future logins instantly.

## Content pipeline

### Create post

```
validate (pydantic, strict allowlists, control-char strip)
  → guard.scan(title, body, what_should_change)
       Layer A regex  → category + actionable reason (422 if hit)
       Layer B spaCy NER (PERSON) → possible_person_identifier
       Layer C Detoxify targeted heads ≥ 0.80 → targeted_harassment
  → embeddings.embed_text (title + body + what-should-change)
       model down → store NULL embedding, post still succeeds
  → INSERT
```

### Related lessons

All embeddings are little-endian float32 blobs; `rank_related` deserializes,
cosine-similarity against the query, filters `≥ RELATED_SIMILARITY_THRESHOLD`
(0.35), sorts by score desc with a UUID tie-break (deterministic), returns
top 3. Invalid blobs are skipped defensively.

### Reactions

`PUT` body must contain at least one known field (`422 empty_reaction`,
`extra=forbid`). SQL is `INSERT … ON CONFLICT(post_id, blind_uid) DO UPDATE
SET <only provided columns> = excluded.…` — concurrent partial updates from
one user merge instead of clobbering (thread-race test included).

## Rate limiting (`backend/app/rate_limits.py`)

In-memory sliding window keyed `(bucket, identity)` where identity is the
client IP (or `blind_uid` for authenticated write attempts). Defaults:
registration options 10/min, login options 10/min, post create 5/5 min,
reactions 30/min. Returns `429` with `Retry-After` and a generic
`rate_limited` detail. Documented limitation: per-process; move to Redis for
multi-worker deployments.

## Machine learning components

| Component | Model | Fallback |
|---|---|---|
| NER (Layer B) | spaCy `en_core_web_sm` | regex-only, `degraded: true` in `/api/health` |
| Toxicity (Layer C) | Detoxify `original-small` (5 heads) | regex-only, degraded flag |
| Embeddings | `all-MiniLM-L6-v2` (384-d) | posts store NULL embedding; related = empty |

Every model loads lazily on first use, catches all exceptions, logs the
error **without the submitted text** to the `veritas.ops` logger, and marks
itself unavailable — a broken model degrades features, never requests.

## Frontend structure (`frontend/src/`)

```
main.jsx → BrowserRouter → SessionProvider → App (Routes)
layouts/MainLayout.jsx     header/nav/theme/auth modal/footer + skip link
pages/FeedPage.jsx         URL-param filters (?dept&topic&sort&page)
pages/PostDetailPage.jsx   reactions, author delete + confirm, related
pages/ComposePage.jsx      counters, guard-error display, local drafts
components/                AuthModal, PostCard, StarRating, ReactionPanel,
                           RelatedLessons, Pagination, ConfirmDialog, states
context/                   SessionContext, UIContext (auth modal bus)
hooks/                     useTheme (persisted), useMeta (cached /api/meta)
api/client.js              fetch wrapper → ApiError{status, code, message}
```

State policy: the server is the source of truth for everything except the
theme (localStorage) and composing drafts (sessionStorage — never sent
anywhere until submit).

## Deployment notes

- Production: `uvicorn backend.app.main:app` behind TLS with `APP_ENV=production`
  (startup refuses weak/missing secrets), `COOKIE_SECURE=true`, and
  `ALLOWED_ORIGIN` set to the real origin. Build the SPA with
  `npm run build` and serve `frontend/dist` from any static host (or mount it
  in FastAPI) — keep `/api` on the same origin.
- Back up `veritas_wall.db`; there is no other state besides model caches.
