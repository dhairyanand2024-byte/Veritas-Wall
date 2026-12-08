# Veritas Wall — Testing

## Quick commands

```bash
# Backend — 136 tests (~90s; ML tests load spaCy + Detoxify once)
.venv/bin/python -m pytest backend/tests -q

# Backend, regex-layer only (fast, ML_MODE stays off)
.venv/bin/python -m pytest backend/tests -q -k "not guard_corpus and not layer_b and not layer_c"

# Guard corpus with the printed metrics report
.venv/bin/python -m pytest backend/tests/test_guard.py::test_guard_corpus_metrics -q -s

# Frontend — 29 tests
cd frontend && npm test

# Production build sanity
cd frontend && npm run build
```

## Backend suite map (136 tests)

| File | Covers |
|---|---|
| `test_auth.py` (25) | invite-gated registration, full attestation/assertion ceremonies, challenge single-use + TTL + kind-mismatch, duplicate credentials, sign-count rules, session expiry/tamper, CSRF origin, rate limits, security-log events |
| `test_invites.py` (7) | code format/entropy, hashes-at-rest, atomic single-use, normalization, CLI script + 0600 output |
| `test_posts.py` (20) | schema init, validation, control-char stripping, guard integration, feed filters/sorts/pagination, detail, delete + ownership + cascade |
| `test_reactions.py` (11) | stars/me-too/helpful, partial updates, strict payloads, one-row-per-user invariant, aggregate stats, threaded race |
| `test_guard.py` (22) | regex positives/negatives + allowlists, NER layer, toxicity layer, degraded modes (no text leaks in logs), explainability, corpus metrics |
| `test_embeddings.py` (14) | float32 serialization, cosine math, rank/threshold/top-k, model-input composition, degraded posting, related endpoint end-to-end |
| `test_privacy.py` (10) | secret-leak scanning of every endpoint, date-only timestamps, schema separation, API contract |
| `test_log_retention.py` (9) | 30-day purge, configured retention, startup maintenance, CLI, event taxonomy, no content in logs |

### How WebAuthn is tested without hardware

`backend/tests/virtual_authenticator.py` implements a **crypto-accurate
virtual authenticator**: it generates real ECDSA P-256 keys, builds real
`fmt: "none"` attestation objects, and signs real `authenticatorData ‖
clientDataJSON` digests. The server's `verify_registration_response` /
`verify_authentication_response` run unmodified — nothing in the verification
path is mocked. This proves challenge binding, origin/RP-ID checks, signature
validation, and sign-count handling end-to-end.

What it does **not** prove: that a specific browser/platform authenticator
interoperates. That is covered by the manual procedure below.

## Guard labelled-corpus metrics

`backend/tests/guard_corpus.json` holds 32 cases (17 must-reject: emails,
phones, course codes, rooms, handles, student IDs, person names, targeted
insults; 15 must-allow: institutional criticism, numbers, dates, building
names, product names). The suite prints:

```
=== Guard labelled-corpus metrics ===
cases: 32  TP=17 FP=0 FN=0 TN=15
precision: 1.000  recall: 1.000
====================================
```

**Interpretation honestly:** this is a sanity corpus we labelled ourselves to
pin guard behavior — not an external moderation benchmark. The test enforces
floor values (precision ≥ 0.75, recall ≥ 0.60) so regressions fail loudly
without pretending to certify production accuracy. Useful signal from
threshold calibration: the worst institutional-criticism case scored 0.051
on Detoxify's toxicity head vs the 0.80 threshold, while the mildest caught
insult scored 0.906 — a wide margin, but English-only.

## Frontend suite map (29 tests)

| File | Covers |
|---|---|
| `feed.test.jsx` (8) | card rendering/labels, "yours" badge, filters + page reset in URL, sort, pagination (Next/Previous), empty state, error state + retry |
| `compose.test.jsx` (7) | auth gate, client validation with no network call, trimmed submit + navigation + draft clear, live counters, draft autosave/restore, guard-rejection display (reason shown, matched text never echoed), optional field omission |
| `detail.test.jsx` (7) | full render + related lessons w/ similarity, anonymous reaction gate, Me-too partial update + server sync, star submit, author delete via confirm dialog (cancel path too), no delete for others, 404 explanation |
| `auth.test.jsx` (7) | modal open/Escape, register tab + security notice, **full mocked registration ceremony** (options → create() → verify with ceremony id), usernameless login ceremony, server-side failure surfacing without prompting the device, sign-out flow, theme toggle + persistence |

Tests use a route-based `fetch` mock whose payloads mirror real backend
schemas (`tests/helpers.jsx`), so a backend contract change breaks the
frontend suite.

The client ceremony goes through `@simplewebauthn/browser`
(`startRegistration`/`startAuthentication`), which decodes the server's
base64url fields (`challenge`, `user.id`, `excludeCredentials`) into the
ArrayBuffers the WebAuthn API requires. Do not hand-roll that conversion:
passing raw JSON options to `navigator.credentials.create()` throws a
`TypeError` (typically in Safari and Chrome) that aborts the ceremony
before any prompt appears. Serialization back to the server is
encoding-idempotent (`utils/webauthn.js`), since the library's output
fields are already base64url strings.

## Manual passkey test (real browser — required before real-world use)

The automated suite uses a virtual authenticator; run this once per platform:

1. Start backend + frontend (README Quick start). Generate an invite:
   `.venv/bin/python backend/scripts/make_invite_codes.py --roles student --count 1`
2. Chrome/Edge: `chrome://settings/passkeys` (or DevTools → Application →
   Passkeys) → **add a virtual authenticator** for `localhost:5173`,
   platform authenticator, UV enabled. Safari: use a real iCloud keychain
   passkey or Touch ID.
3. Open `http://localhost:5173` → **Sign in → Register** → paste the invite,
   role Student → **Create passkey & register**. Expect the device prompt
   and, after it, the header chip `#xxxxxxxx`.
4. **Sign out → Sign in** → the usernameless prompt appears (no username
   entered!) → sign in → chip returns with the **same** 8 chars.
5. Negative checks: submit a post containing `test@example.com` → 422
   privacy-guard message; post a clean lesson → appears in the feed; click
   Me too → count increments; reload → state persists.
6. Optional WebAuthn regression checks in DevTools: cancel the prompt
   (expect a friendly "cancelled" message, not a crash); register a second
   device passkey only via a fresh invite (duplicate credential ⇒ "already
   registered").

## CI recipe

```yaml
backend:  .venv/bin/python -m pytest backend/tests -q
frontend: cd frontend && npm ci && npm test && npm run build
```

Backend ML tests need the model downloads once (cache them):
`.venv/bin/python -m spacy download en_core_web_sm && .venv/bin/python backend/scripts/warmup_models.py`.
With `ML_MODE=off` (the test default for non-guard suites) the ML-dependent
tests skip or exercise degraded paths instead.
