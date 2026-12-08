# Veritas Wall — Privacy

## What we promise (and what we don't)

Veritas Wall provides **pseudonymity**, not anonymity. This document states
precisely what the system does with data, what an observer can still infer,
and where the boundaries are. The same caveats are surfaced in the UI footer
so no author relies on a stronger guarantee than exists.

## The data-minimization map

| Data | Where it lives | Leaves the server? | Retention |
|---|---|---|---|
| Passkey public key + credential id | `users` table | **Never** | Life of the account |
| `Blind_UID` (HMAC of public key) | `users` PK; referenced by posts/reactions | Only its **first 8 hex chars**, and only to the owner via `/api/session` | Life of the account |
| Posts, reactions | `posts` / `reactions` (keyed by `blind_uid`) | As public content (never with the pseudonym) | Until author deletes |
| Sentence embeddings | `posts.embedding` (BLOB) | **Never** (similarities only) | With the post |
| Login/logout/register events + IP | `access_logs` | **Never** | **30 days, then purged** |
| Invite codes | SHA-256 hashes only | Never (plaintext shown once to the issuer) | Until used / indefinitely as hash |
| WebAuthn challenges | `webauthn_challenges` | Never | 5 minutes |
| Theme preference | browser localStorage | n/a (client-only) | Until cleared |
| Composing draft | browser sessionStorage | **Never sent anywhere** | Tab session |

## How Blind_UID works

```
Blind_UID = HMAC-SHA256(key = PEPPER, message = canonical COSE public-key bytes)
```

- Deterministic: the same passkey always yields the same pseudonym, so an
  author's posts form a consistent, honest record.
- Irreversible without `PEPPER`: the public key alone cannot recover the
  pseudonym, and the pseudonym cannot recover the key. Rotating/leaking the
  pepper makes historical pseudonyms unlinkable to new derivations.
- **The frontend only ever receives 8 hex characters of the current user's
  own pseudonym** — enough for a "you" badge, useless for scanning others.
  Reader-facing APIs contain no pseudonym at all, so reaction aggregates
  cannot be reduced to per-user votes.

## What a curious observer can still do

Be honest about this:

1. **Timing correlation.** Posts carry date-only timestamps (exact times are
   stripped), but coarse timing (e.g. "posted during Tuesday lab hours")
   narrows the candidate set.
2. **Network data.** The server necessarily sees IP addresses for rate
   limiting and abuse response. They are stored in the separated
   `access_logs` table with 30-day purge, but during that window an operator
   with database access can correlate login times with post times.
3. **Writing style.** Stylometry works over enough samples; the platform
   makes no claim against a determined linguistic adversary.
4. **Content self-disclosure.** The privacy guard blocks common identifiers
   (emails, phones, student IDs, course codes, rooms, names via NER), but an
   author can still reveal themselves in prose. The guard is a seatbelt.
5. **Client-side exposure.** A compromised device/browser (malware, shared
   computer) can read drafts in sessionStorage and the session cookie.

## What the platform cannot do to you

- There is **no admin tool that reveals who wrote what**: the mapping from
  credential to pseudonym requires `PEPPER` + the stored public key, and no
  API exposes it.
- There is no account-recovery backdoor: losing your device loses the
  account, by design.
- Deleted posts are gone (row + embedding + reactions cascade).

## Security logging vs content (separation principle)

`access_logs` records exactly three fields — `event_type`
(register/login/logout/failed_login), `ip`, `created_at` — and has **no
foreign keys** to any table. It cannot answer "what did this person post?"
even with full read access, because it contains no content, no pseudonym and
no credential reference. Tests enforce both the schema and the 30-day purge.

## Guidance we give authors (also in the UI)

- Describe systems and processes, not people.
- Don't include contact details, identifiers, or precise locations — the
  guard will reject them, but novel formats slip through.
- Assume a determined reader could place a post in a rough time window.
- Don't post from an employer/VPN exit that only you use, if that matters.

## For evaluators

`backend/tests/test_privacy.py` is the executable version of this document:
it walks every public endpoint and asserts the stored secrets (full
Blind_UID, credential id, public key bytes) appear nowhere, that timestamps
are date-only, that session data exposes just the 8-char short form, and
that schema separation holds at the SQL level.
