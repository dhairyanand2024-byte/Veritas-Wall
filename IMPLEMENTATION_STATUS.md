# Veritas Wall — Implementation Status

Honest status of every requirement in the project specification, with where
each piece lives and how it was verified. Nothing here is claimed without a
test or a manual procedure backing it.

**Last verified:** 2026-10-29 · backend 136/136 tests green · frontend 29/29
tests green · production build succeeds · live end-to-end run verified
(uvicorn + Vite dev server, real HTTP through the proxy, seeded demo data,
real-browser smoke test of feed/detail/related rendering).

**Client passkey ceremony fix (2026-10-29):** a real-browser Safari
registration failed with a generic error. Root cause was client-side: the
server's `publicKey` options (base64url strings for `challenge`, `user.id`,
`excludeCredentials`) were passed to `navigator.credentials.create()`
without full decoding, throwing a `TypeError` that a catch-all masked. The
modal now uses `@simplewebauthn/browser`'s `startRegistration` /
`startAuthentication` (spec-recommended), serialization is
encoding-idempotent, and unknown browser errors surface their technical
name. Verified by driving the real library against the live server:
options accepted, verify payload parsed by the server schema (only the
deliberately fake signature failed).

---

## 1. Backend (FastAPI + SQLAlchemy 2.x + SQLite)

| Requirement | Status | Where |
|---|---|---|
| FastAPI app factory + lifespan | ✅ | `backend/app/main.py` |
| SQLAlchemy 2.x typed models | ✅ | `backend/app/models.py` |
| SQLite (file-per-env via `DATABASE_URL`) | ✅ | `backend/app/db.py`, schema auto-created on startup |
| Pydantic schemas (strict, extra=forbid) | ✅ | `backend/app/schemas.py` |
| WebAuthn (webauthn 3.0.1) | ✅ | `backend/app/auth.py` |
| itsdangerous session cookies (HttpOnly) | ✅ | `backend/app/sessions.py` |
| Invite codes (atomic single-use) | ✅ | `backend/app/invites.py`, `backend/app/security.py` |
| Custom sliding-window rate limiter | ✅ | `backend/app/rate_limits.py` (spec allows "equivalent") |
| Security access log (separated, 30-day purge) | ✅ | `backend/app/logging_security.py` |
| Config validated at startup, refuses unsafe prod settings | ✅ | `backend/app/config.py` |
| Security headers + size limit + CSRF origin check middleware | ✅ | `backend/app/main.py` |
| Graceful degradation when ML models fail | ✅ | guard/embeddings never crash a request |

## 2. Privacy guard (3 layers, `backend/app/guard.py`)

| Layer | Tech | Status |
|---|---|---|
| A: deterministic patterns (email, phone, course codes, rooms, handles, student IDs) | regex + env allowlist | ✅ always on |
| B: possible person identifiers | spaCy `en_core_web_sm` NER | ✅ degrades honestly |
| C: targeted harassment | Detoxify `original-small` (threshold 0.80) | ✅ degrades honestly |

- ✅ Rejections return `422 {"detail": {"code": "privacy_guard_rejected", "reason": ..., "category": ...}}` with plain-language, actionable reasons that never echo the matched content.
- ✅ Guard runs on create-post (server side) — never trusted to the client.
- ✅ **Labelled corpus (32 cases): precision 1.000, recall 1.000 (TP=17 FP=0 FN=0 TN=15).** These are *our* sanity-labelled cases, printed by `pytest backend/tests/test_guard.py -q -s`; they are not an external benchmark.

## 3. Blind_UID pseudonymity

- ✅ `Blind_UID = HMAC-SHA256(key=PEPPER, message=canonical COSE public-key bytes)` — `backend/app/security.py::derive_blind_uid`, unit-tested against an independent recomputation.
- ✅ Frontend receives **only the first 8 hex chars of its own** Blind_UID (`/api/session`).
- ✅ No credential ids, public keys, embeddings, or exact timestamps in any public response — enforced by `backend/tests/test_privacy.py` (scans every public endpoint for the stored secrets).

## 4. Posts, reactions, related lessons

- ✅ Feed with department/topic filters, 4 sorts (newest, attention ≥3 stars, me-too, helpful), pagination (page ≤ 50/page).
- ✅ Reactions: stars 1–5, Me too, Helpful — one row per (user, post), partial updates merge atomically (`ON CONFLICT DO UPDATE`), race-tested with threads.
- ✅ Related lessons: sentence-transformers `all-MiniLM-L6-v2` (384-d, float32 little-endian), cosine ≥ 0.35, top-3, deterministic tie-break; posting degrades gracefully if the model is down.

## 5. Frontend (React 18 + Vite + React Router)

| Requirement | Status |
|---|---|
| Feed page (filters/sort/pagination in URL) | ✅ |
| Post detail (reactions, delete+confirm, related) | ✅ |
| Compose (counters, guard errors, local draft autosave) | ✅ |
| Passkey register/login modals (@simplewebauthn/browser 10) | ✅ |
| Session chip (#short-id), sign-out | ✅ |
| Light/dark themes (persisted) | ✅ |
| Monochrome design system, WCAG 2.1 AA (focus rings, skip link, aria states, reduced motion) | ✅ `src/styles/global.css` |
| Vitest + Testing Library (29 tests) | ✅ `npm test` green |

## 6. Tests

| Suite | Count | Result |
|---|---|---|
| Backend (`pytest backend/tests`) | 136 | ✅ all green |
| Frontend (`npm test`) | 29 | ✅ all green |
| Production build (`npm run build`) | — | ✅ |

Backend coverage includes full WebAuthn ceremonies against a deterministic
virtual authenticator using **real ECDSA P-256 crypto** (no verification code
mocked), privacy-leak scanning, log-retention, invite atomicity and reaction
race conditions.

## 7. Scripts

- ✅ `backend/scripts/make_invite_codes.py` — hashed-at-rest codes, 0600 file output
- ✅ `backend/scripts/purge_access_logs.py` — manual 30-day purge
- ✅ `backend/scripts/warmup_models.py` — pre-download ML weights
- ✅ `backend/scripts/seed_demo.py` — demo data for the walkthrough

## 8. Docs

- ✅ `README.md` — startup commands, features, limitations
- ✅ `docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `docs/PRIVACY.md`,
  `docs/TESTING.md` (incl. manual passkey procedure), `docs/DEMO_GUIDE.md`
- ✅ `.env.example`, `.gitignore`

## Known limitations (documented, not hidden)

1. **No real platform authenticator was exercised in this environment.** The
   entire server-side ceremony is proven end-to-end with a virtual
   authenticator using real crypto; the browser ceremony has a written manual
   test procedure in `docs/TESTING.md` § Manual passkey test.
2. **ML guard quality is bounded by its labelled corpus.** Precision/recall
   1.000 is over 32 hand-labelled cases, not a production moderation
   benchmark. Detoxify is English-centric.
3. **Rate limiting is per-process and in-memory** — fine for a single
   uvicorn worker; a multi-worker deployment needs Redis (noted in
   `docs/SECURITY.md`).
4. **Pseudonymity ≠ anonymity.** Posting times, network-level data (IPs are
   logged for security and purged at 30 days) and writing style can correlate
   posts. Stated plainly in the UI footer and `docs/PRIVACY.md`.
5. **macOS framework Python quirk:** `config.py` points `SSL_CERT_FILE` at
   the certifi bundle when the system has none, so model downloads verify
   correctly. This does not weaken verification.
