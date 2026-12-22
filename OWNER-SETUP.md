# Owner setup

Everything you (the owner) need to set up to run Saras, and every variable in one place.

Saras keeps its settings in **two files** in the repo folder, both git-ignored:

| File | What goes in it | Start from |
| --- | --- | --- |
| `saras.toml` | Who you are and how Saras behaves. Not secret | `saras.example.toml` |
| `.env` | Keys, tokens and passwords. **Secret: never commit or share it** | `.env.example` |

```
cp saras.example.toml saras.toml
cp .env.example .env
```

Each story adds what it needs. You don't need everything on day one: the tables below say which story first needs each item. Items for stories that aren't built yet are marked *planned*; their exact names are confirmed when that story is built, and the build updates this file.

---

## A. Your computer

| Need | Check with | Get it |
| --- | --- | --- |
| Python 3.12 or newer | `python --version` | python.org (tick "Add to PATH" on Windows) |
| Git | `git --version` | `winget install Git.Git` |
| Docker Desktop (runs Attendee) | `docker --version` | docker.com. On Windows it uses WSL2; turn that on when it asks |
| ffmpeg (audio conversion) | `ffmpeg -version` | `winget install Gyan.FFmpeg` |

Install Saras itself from the repo folder:

```
python -m venv .venv
.venv\Scripts\Activate.ps1        # Windows (PowerShell)
source .venv/bin/activate         # Linux, macOS, WSL
pip install -e ".[dev]"
```

---

## B. Every setting

### `saras.toml` (who you are, behaviour)

| Setting | What it is | Story |
| --- | --- | --- |
| `owner.name` | Your name, as Saras says it ("Saras, *Loknath*'s AI assistant") | 1 |
| `owner.display_names` | Every name you appear as in meetings, so Saras knows when you're addressed and when you're present | 1 |
| `owner.email` | Your own email: briefings and notices go here | 1 |
| `owner.time_zone` | e.g. `Asia/Kolkata` | 1 |
| `meetings.max_minutes` | Saras leaves after this long (default 90) | 1 |
| `meetings.caption_language` | Meet caption language, e.g. `en-US` (only names and timing are relied on) | 1 |
| `meetings.alone_grace_seconds` | How long Saras waits before leaving once everyone else has gone (default 20) | 1 |
| `attendee.base_url` | Where your local Attendee runs (default `http://localhost:8000`) | 1 |
| `realtime.port` | Port for Saras's audio server (default 8765) | 1 |
| `realtime.public_url` | How Attendee inside Docker reaches Saras (default `ws://host.docker.internal:8765`) | 1 |
| GPU type, monthly GPU limit ($25 default) | *planned* | 2 |
| Gemini model, per-meeting cost cap ($0.50 default), chime-in limit (3) | *planned* | 3 |
| Repos Saras may read (`saras repos add owner/name`), working days | *planned* | 4 |
| `keep_meetings` (keep transcripts after the briefing; off by default) | *planned* | 5 |
| `eval_capture` (turn real meetings into test scenarios; off by default) | *planned* | 8 |

### `.env` (secrets)

| Variable | What it is | Where to get it | Story |
| --- | --- | --- | --- |
| `ATTENDEE_API_KEY` | Lets Saras control your local Attendee | Section C1 | 1 |
| `SARAS_TEST_MEET_URL` | A Meet link you control, only for live tests | Any Meet you create | 1 (optional) |
| `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET` | Your Modal account (GPU for speech) | Section C3 | 2 (*planned*) |
| `GEMINI_API_KEY` | Gemini, the brain | Section C4 | 3 (*planned*) |
| `SARAS_GITHUB_TOKEN` | Read-only GitHub token for your activity (named so it never clashes with GitHub Actions' own `GITHUB_TOKEN`) | Section C5 | 4 (*planned*) |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` | Saras's Gmail account, for sending briefings | Section C6 | 5 (*planned*) |
| `BRIEFING_TO` | Where briefings go (defaults to `owner.email`) | Your address | 5 (*planned*) |
| `SARAS_GOOGLE_CLIENT_FILE` | Path to the Google OAuth client file, for Saras's calendar | Section C7 | 6 (*planned*) |

Other environment variables you normally don't need: `SARAS_CONFIG` (use a different `saras.toml`), `SARAS_STATE_DIR` (where Saras keeps its local data).

---

## C. Accounts, in the order you'll need them

### C1. Attendee (Story 1): joins the meetings

1. Start it: `saras attendee up` (Docker Desktop must be running).
2. Open `http://localhost:8000`, create an account, then create an **API key**.
3. Put it in `.env` as `ATTENDEE_API_KEY`.

Full details and troubleshooting: `docs/attendee.md`.

### C2. A Google account for Saras (Stories 1, 5, 6)

Create a **free Gmail account** for Saras, e.g. "Saras, Loknath's assistant". Google may ask for a phone number.

- **Joining Meet:** Saras joins as a **guest**, and someone in the meeting clicks Admit. (Signing the bot in to Meet needs a paid Google Workspace account on your own domain, per Attendee's docs; without one, guest is the mode.)
- **Calendar:** you invite this account to meetings you want Saras at (Story 6).
- **Email:** briefings are sent from it (Story 5).

### C3. Modal (Story 2): free GPU for speech

1. Sign up at modal.com (Starter plan, $0).
2. **Add a card**: it raises the free credit from $5 to $30 a month. It isn't charged as long as you stay inside the credit.
3. **Set a workspace spending limit** (Settings → Usage and billing) so nothing beyond the free credit can ever be charged. Saras's own budget guard stops at $25 too.
4. Run `modal token new`, then copy the token id and secret into `.env`.
5. Record your voice sample: 10 to 30 seconds of you talking normally, no background noise, WAV or MP3. Then `saras voice set <file>` (Story 2).

### C4. Gemini (Story 3): the brain

1. aistudio.google.com → **Get API key**.
2. **Turn on billing** for that Google Cloud project (paid tier), so your meeting content isn't used for training. Expect a few dollars a month at most.
3. In Google Cloud → Billing → Budgets, set a **low budget alert** (e.g. $5).
4. Put the key in `.env` as `GEMINI_API_KEY`.

### C5. GitHub token (Story 4): your work activity

1. github.com → Settings → Developer settings → **Fine-grained tokens** → Generate.
2. Repository access: **only the repos Saras should read**.
3. Permissions, all **read-only**: Contents, Pull requests, Issues, Metadata.
4. Put it in `.env` as `SARAS_GITHUB_TOKEN`, then `saras repos add owner/name` for each repo.
5. Organisation repos may need the organisation to approve the token.

### C6. Gmail app password (Story 5): sending briefings

1. Sign in as **Saras's** Google account → myaccount.google.com → Security → turn on **2-Step Verification**.
2. Security → **App passwords** → create one for "Mail".
3. In `.env`: `GMAIL_ADDRESS` (Saras's address), `GMAIL_APP_PASSWORD` (the 16-character password), `BRIEFING_TO` (your address).

### C7. Google Calendar (Story 6): automatic joining

1. console.cloud.google.com → create a project (free) → enable the **Google Calendar API**.
2. APIs and services → Credentials → **OAuth client ID** → type **Desktop app** → download the JSON file.
3. Put its path in `.env` as `SARAS_GOOGLE_CLIENT_FILE`.
4. Run `saras calendar connect` and sign in as **Saras's** account.

---

## D. The repo's automatic builds (already done)

| Item | Where | Status |
| --- | --- | --- |
| Claude GitHub App on `saras-ai` | github.com/settings/installations | Done |
| `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) | Repo → Settings → Secrets and variables → Actions | Done |

How builds work: `handoffs/README.md`. Each story's PR is tested and merged automatically, and the next story starts.

---

## E. What it costs

| Thing | Cost |
| --- | --- |
| Attendee, Saras, Whisper, Chatterbox, Kokoro | Free, open source |
| Modal GPU | Free within $30 credit a month (a daily standup uses about $4 to $5) |
| Gemini | A few cents per meeting, a few dollars a month at most |
| Gmail, Google Calendar, GitHub | Free |

---

## F. Checking it all works

- After Story 1: `saras test-call <meet-url> --guest` (someone admits Saras).
- After Story 9: `saras doctor` checks every item above and says how to fix anything missing.
