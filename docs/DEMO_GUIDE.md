# Veritas Wall — Demo Guide

A 10-minute walkthrough you can run for instructors or reviewers. It shows
every headline feature with the exact commands and what to point at.

## 0. Start everything (2 min)

```bash
# Terminal 1 — backend (repo root)
.venv/bin/uvicorn backend.app.main:app --reload

# Terminal 2 — frontend
cd frontend && npm run dev
```

Open **http://localhost:5173**. Sanity: http://localhost:8000/api/health
should show `"guard": {"regex": "active", "toxicity": "local", ...}` with
`"degraded": false` once models are loaded.

Seed a demo database instantly (optional):

```bash
.venv/bin/python backend/scripts/seed_demo.py
```

## 1. Invite-gated registration + passkey (2 min)

```bash
.venv/bin/python backend/scripts/make_invite_codes.py --roles student,professor --count 1
```

1. On the site: **Sign in → Register** → paste one code, role *Student* →
   **Create passkey & register** → the OS/browser passkey prompt appears
   (Touch ID, Windows Hello, or the Chrome virtual authenticator).
2. After it succeeds, point at the header chip **`#a1b2c3d4`-style**:
   > "That's a pseudonym derived from the passkey's public key with a
   > server-side HMAC pepper. The server never receives a password, and the
   > full pseudonym never reaches the browser — only these 8 characters."

**Demo line:** *"Registration is the only place an invite code is ever used —
and it's consumed atomically at the moment the passkey is proven, not before.
Failed verification never burns a code."*

## 2. Anonymous posting + the privacy guard (2 min)

1. **Write** → pick department/topic → title + body → **Publish anonymously**.
2. First, show a rejection: put `reach me at sam.doe@uni.example` in the
   body → Publish → the 422 appears:
   > *"Blocked by the privacy guard: Remove the email address…"*
   > Notice the message never repeats what was detected.
3. Try `CS 340`, `Room 302`, `+1 555 123 4567`, or a person's name
   (`Professor Jane Doe…`) — each is caught by a different layer:
   regex patterns, spaCy NER, then Detoxify for targeted harassment
   (`"you are a useless idiot…"`).
4. Clean up the text → publish → you land on your lesson.

**Demo line:** *"Three layers — deterministic patterns, NER, toxicity
classification — and institutional criticism sails through with a wide
margin. On our 32-case labelled corpus: precision 1.000, recall 1.000.
The guard rejects with a plain-language reason, never the matched content."*

## 3. Reactions and feed mechanics (1 min)

1. Open any lesson → click **★4**, **Me too**, **Helpful**; reload — state
   persists; the count moves.
2. Back on the feed: switch **Sort** between Newest / Attention / Me too /
   Helpful; add department + topic filters; page forward. Point at the URL:
   > "All filter state lives in the URL — shareable, back-button friendly."
3. Open DevTools → Network to show a reaction PUT sends **only its own
   field** (`{"me_too": true}`) and the server merges partial updates into a
   single row per user.

## 4. Related lessons (1 min)

Open a posted lesson and scroll to **Related lessons**:
> "Sentence embeddings (all-MiniLM-L6-v2) of title+body, cosine similarity
> ≥ 0.35, top 3. If you write two similar lessons they link automatically."

(With `seed_demo.py` data there are instant matches.)

## 5. Author powers + delete (30 s)

On your own lesson: **Delete lesson** → confirmation dialog → gone. The
button never appears on other people's posts (server enforces 403 anyway).

## 6. The privacy story in 60 seconds (1 min)

- Show `/api/session` response: `{"authenticated": true, "blind_uid_short": "a1b2c3d4"}`
  — the entire identity surface the frontend gets.
- Show the footer notice:
  > *"Pseudonymity is not full anonymity" — timing, network and style can
  > still correlate posts. IPs are logged for security and purged after 30
  > days, in a table with no connection to content.*
- Show `docs/PRIVACY.md` data-minimization table if asked hard questions.

## 7. Dark mode + accessibility (20 s)

Toggle 🌙/☀️ in the header (persisted). Mention: keyboard-only navigation
(skip link, visible focus rings), aria states on tabs/reactions/dialogs,
`prefers-reduced-motion` respected.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Health shows `degraded: true` | Models not downloaded: `.venv/bin/python -m spacy download en_core_web_sm && .venv/bin/python backend/scripts/warmup_models.py` |
| Passkey prompt never appears | Passkeys require localhost or HTTPS; try the Chrome virtual authenticator (`chrome://settings/passkeys`) |
| "That invite code is not valid" | Codes are single-use; generate fresh ones |
| 429 Too many requests | Per-IP windows by design; wait a minute or restart uvicorn for the demo |
| Frontend can't reach API | Backend must be on :8000 (Vite proxies /api) |

## One-paragraph summary (for the report card)

> Veritas Wall is an invite-only, passkey-authenticated platform where
> university members publish anonymous post-mortems under an HMAC-derived
> pseudonym. A three-layer ML/regex privacy guard blocks doxxing vectors and
> targeted harassment at write time with explainable rejections;
> sentence-embedding similarity surfaces related lessons; reactions merge
> atomically per user; security logs are schema-separated and purged at 30
> days; and the whole privacy contract is enforced by 136 backend tests plus
> an executable privacy audit.
