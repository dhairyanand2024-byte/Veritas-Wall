# Veritas Wall

Anonymous post-mortems from a verified university community. Invite-only
members with a passkey publish constructive "what went wrong / what should
change" lessons under a stable pseudonym; their real identity never travels
with the content.

- **Auth:** WebAuthn passkeys (discoverable credentials — no passwords)
- **Pseudonymity:** `Blind_UID = HMAC-SHA256(PEPPER, canonical public key)`
- **Privacy guard:** regex → spaCy NER → Detoxify, with honest degradation
- **Related lessons:** sentence-transformers cosine similarity (top-3)
- **Frontend:** React + Vite, monochrome, light/dark, WCAG 2.1 AA
- **Backend:** FastAPI + SQLAlchemy 2 + SQLite, 136 tests
- **Frontend tests:** 29 (Vitest + Testing Library)

---

## Quick start

Prereqs: Python 3.12+, Node 18+.

### 1. Backend

```bash
cd /path/to/repo
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt

# Secrets (placeholders for local dev only — real deployments MUST generate
# fresh values; see .env.example)
printf 'PEPPER=%s\nSESSION_SECRET=%s\n' \
  "$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))')" \
  "$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))')" > .env

# One-time ML model downloads (spaCy English model + Detoxify weights)
.venv/bin/python -m spacy download en_core_web_sm
.venv/bin/python backend/scripts/warmup_models.py

# Run (from the repo root)
.venv/bin/uvicorn backend.app.main:app --reload
# → API on http://localhost:8000  (docs at /docs)
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
# → http://localhost:5173  (proxies /api → :8000)
```

### 3. Invite codes (required before anyone can register)

Registration is invite-only — no invite codes exist until you generate them, so
no account can be created until this step is run:

```bash
.venv/bin/python backend/scripts/make_invite_codes.py --roles student,staff,professor --count 2
```

Demo data (optional):

```bash
.venv/bin/python backend/scripts/seed_demo.py
```

### Tests

```bash
.venv/bin/python -m pytest backend/tests -q      # 136 tests
cd frontend && npm test                          # 29 tests
cd frontend && npm run build                     # production build
```

---

## How it works (short version)

1. **Register** with a single-use invite code → the browser creates a
   passkey → the server verifies the attestation, derives
   `Blind_UID = HMAC-SHA256(PEPPER, public key bytes)`, stores the account,
   and consumes the invite **in the same transaction** (failed verification
   never burns a code).
2. **Sign in** usernameless: the server issues a challenge (single-use,
   5-minute DB row), the device signs it, the server finds the user by
   credential id and re-issues a signed HttpOnly session cookie.
3. **Post** → the three-layer privacy guard scans title/body; a rejection is
   a 422 with a plain-language reason and *never echoes the matched text*.
   A sentence embedding is stored for related-lesson search.
4. **React** (stars / Me too / Helpful): one row per user per post, partial
   updates merge atomically.
5. **Read**: public responses contain no credential material, no embedding,
   no exact timestamps (dates only), and only the first 8 hex characters of
   *your own* pseudonym.

Full details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
[docs/SECURITY.md](docs/SECURITY.md) · [docs/PRIVACY.md](docs/PRIVACY.md) ·
[docs/TESTING.md](docs/TESTING.md) · [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md)

## API surface (summary)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | status + guard/embedding model availability |
| GET | `/api/meta` | departments, topics, sorts, roles, limits |
| GET | `/api/session` | `{authenticated, blind_uid_short}` (8 hex chars) |
| POST | `/api/auth/register/options` + `/verify` | invite + attestation ceremony |
| POST | `/api/auth/login/options` + `/verify` | usernameless assertion ceremony |
| POST | `/api/logout` | clears the session cookie |
| GET | `/api/posts` | feed: `dept`, `topic`, `sort`, `page`, `page_size` |
| POST | `/api/posts` | guarded create (auth required) |
| GET/DELETE | `/api/posts/{id}` | detail / author-only delete |
| PUT | `/api/posts/{id}/reaction` | partial `{stars?, me_too?, helpful?}` |
| GET | `/api/posts/{id}/related` | top-3 cosine-similar lessons |
| GET | `/api/posts/{id}/my-reaction` | the caller's own reaction |

## Limitations (read before trusting it with real stories)

1. **Pseudonymity, not anonymity.** IPs are logged for security (30-day
   purge) and posting times/style can correlate posts. Don't post anything
   you couldn't say publicly twice.
2. **The guard is a seatbelt, not a guarantee.** Its 32-case labelled corpus
   scores precision/recall 1.000, but that corpus is ours; Detoxify is
   English-centric; new attack phrasings will slip through. Appeals/moderation
   policy is out of scope.
3. **Rate limits are per-process** (in-memory). Use one worker, or port the
   limiter to Redis before scaling out.
4. **Real-hardware passkey flows were not exercised in this environment** —
   ceremonies are verified end-to-end with a crypto-accurate virtual
   authenticator, and the client ceremony code (via
   `@simplewebauthn/browser`'s `startRegistration`/`startAuthentication`)
   has been driven against the live server with real option payloads; only
   the final signature step requires a genuine authenticator. The manual
   browser procedure is in `docs/TESTING.md`.
5. **SQLite** is the datastore: correct and transactional, but single-node.

## Repository layout

```
backend/app/        FastAPI app (auth, posts, reactions, guard, embeddings…)
backend/tests/      136 pytest tests incl. virtual WebAuthn authenticator
backend/scripts/    invite codes, log purge, model warmup, demo seed
frontend/src/       React app (pages, components, contexts, styles)
frontend/tests/     29 Vitest tests
docs/               architecture, security, privacy, testing, demo guide
```
