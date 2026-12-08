# Veritas Wall — Security

Threat model in one line: keep *readers* from learning who wrote a post, and
keep *abusers* from harassing people or harvesting the member list — while
acknowledging what a web app cannot promise (see PRIVACY.md).

## Authentication

- **WebAuthn passkeys only** (webauthn 3.0.1). No passwords, no email
  resets, no account enumeration via login (generic `invalid_passkey`).
- **Discoverable credentials** (`resident_key: REQUIRED`) enable usernameless
  login; the server resolves the account from the verified credential id.
- **Challenges are DB rows**: single-use (consumed by atomic UPDATE before
  crypto verification — a failed verify burns the challenge, so nothing can
  be retried), 5-minute TTL, and typed (`registration` vs `login`), so a
  login challenge can never be replayed as a registration.
- **Signature counter** stored and checked per WebAuthn rules (cloned-
  authenticator signal); authenticators that legitimately report 0 keep
  working.
- **Session**: `itsdangerous` signed, HttpOnly, SameSite=Lax cookie with an
  absolute TTL (`SESSION_TTL_MINUTES`). `Secure` flag via `COOKIE_SECURE`.
  Tampered/expired cookies verify as signed-out rather than crashing.

## Registration abuse

- **Invite codes**: 20 chars from a 32-symbol alphabet with ambiguous glyphs
  (0/O/1/I/L) removed ≈ 100 bits of entropy; only SHA-256 hashes are stored;
  normalization (uppercase, separators stripped) makes human transcription
  forgiving without weakening hashing.
- **Atomic single-use**: consumption is
  `UPDATE invite_codes SET used=true WHERE code_hash=? AND used=false` in
  the *same transaction* as user creation — a crash, a failed attestation or
  a duplicate credential rolls the whole thing back; a success consumes
  exactly one code. Verified by tests including role mismatch and
  duplicate-credential paths.
- Role is fixed by the invite (client cannot pick a privileged role).

## Web layer

| Control | Implementation |
|---|---|
| CSRF | Origin header validated on unsafe methods (`ALLOWED_ORIGIN`) + SameSite=Lax cookies. 403 `csrf_origin_rejected`. |
| Security headers | CSP `default-src 'self'; script-src 'self'; connect-src 'self'` (no inline scripts anywhere in the SPA), `X-Content-Type-Options: nosniff`, `Referrer-Policy`, frame denial. |
| Request size | 1 MiB cap enforced before body parsing. |
| Strict schemas | `extra='forbid'` everywhere; taxonomy allowlists server-side; control characters stripped from text. |
| Rate limits | Sliding windows per IP (auth endpoints, post creation) and per account (reactions); 429 + `Retry-After`. In-memory per process — see limitations. |
| Error hygiene | Generic messages; guard rejections never echo matched content; tracebacks never serialize to clients; operational logs never contain submitted text. |

## Data separation (the core privacy control)

```
users(credential_id, public_key, blind_uid)
   │                      ▲
   │  NO foreign keys     │ HMAC only (server-side)
   ▼                      │
posts/reactions(owner_blind_uid)     access_logs(event, ip, time) ← no FKs
```

- Content rows reference `blind_uid` only. The credential material that
  could identify a device is in a different table with no join path.
- `access_logs` has **zero foreign keys** and stores exactly
  `{event_type, ip, created_at}` — enforced by tests that assert the column
  set. Retention: 30 days (`ACCESS_LOG_RETENTION_DAYS`), purged at startup
  and via `backend/scripts/purge_access_logs.py`.
- The API layer is separately tested to never serialize `blind_uid`,
  `public_key`, `credential_id`, `sign_count`, `embedding` or exact
  timestamps (`backend/tests/test_privacy.py` scans every public endpoint
  for the actual stored secrets).

## Server secret handling

- `PEPPER` (HMAC key for Blind_UID) and `SESSION_SECRET` come from the
  environment; `.env` is git-ignored and `.env.example` ships placeholders
  only.
- Production startup (`APP_ENV=production`) **refuses** to boot with missing
  or obviously weak secrets (length/placeholder checks).
- Keys never leave the process: no key material in logs, errors, or API
  responses (tested).

## Machine-learning guard as a security control

Layer C (Detoxify) exists to stop *targeted harassment*; Layers A/B stop
doxxing vectors. This is abuse-prevention, not content suppression:
institutional criticism in our corpus scores ≤ 0.051 against the 0.80
threshold — a 15× margin (documented in TESTING.md). Rejections carry a
category + actionable reason so authors can fix and resubmit.

## Known limitations (by design or pragmatism)

1. **Per-process rate limiting** — one uvicorn worker is fine; scale-out
   needs a shared store.
2. **Stable pseudonyms are linkable over time.** Anyone can correlate all
   posts by one author (that is the feature). Compartmentalize with separate
   invites/devices if unlinked pseudonyms are required.
3. **No moderation/appeals workflow** — the guard is deterministic +
   thresholded; false positives can only be resolved by rewriting the post.
4. **No account recovery.** Losing every device loses the account; there is
   deliberately no admin override that could de-anonymize members.
5. **Transport security is deployment's job** — run behind TLS with
   `COOKIE_SECURE=true`; localhost dev runs without TLS by necessity.
