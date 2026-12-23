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

**The quick way:** run `./setup.sh` (Linux, WSL) or `.\setup.ps1` (Windows), then `saras init` (a wizard that asks for everything below, one step at a time, and checks each answer), then `saras doctor` (checks it all and says how to fix what is wrong). Full walkthrough: `docs/quick-start.md`; account guides: `docs/accounts.md`. This file is the reference.

Each story adds what it needs. You don't need everything on day one: the tables below say which story first needs each item. Nothing is *planned* any more: every story is built.

---

## A. Your computer

| Need | Check with | Get it |
| --- | --- | --- |
| Python 3.12 or newer | `python --version` | python.org (tick "Add to PATH" on Windows) |
| Git | `git --version` | `winget install Git.Git` |
| Docker Desktop (runs Attendee) | `docker --version` | docker.com. On Windows it uses WSL2; turn that on when it asks |
| ffmpeg (audio conversion) | `ffmpeg -version` | `winget install Gyan.FFmpeg` |
| Node.js 20 or newer (only to build the page once; Story 7) | `node --version` | nodejs.org, or `winget install OpenJS.NodeJS.LTS` |

Install Saras itself from the repo folder: `./setup.sh` or `.\setup.ps1` does all of the following for you (and checks the table above). By hand:

```
python -m venv .venv
.venv\Scripts\Activate.ps1        # Windows (PowerShell)
source .venv/bin/activate         # Linux, macOS, WSL
pip install -e ".[dev]"
cd ui && npm install && npm run build && cd ..     # builds your page (Story 7), once and after updates
```

---

## B. Every setting

### `saras.toml` (who you are, behaviour)

| Setting | What it is | Story |
| --- | --- | --- |
| `owner.name` | Your name, as Saras says it ("Saras, *Ada*'s AI assistant") | 1 |
| `owner.display_names` | Every name you appear as in meetings, so Saras knows when you're addressed and when you're present. Story 6 matches them exactly (ignoring case) against the meeting's participants: if you are there, Saras only takes notes. List each form you appear as, e.g. `["Ada Example", "Ada"]`. Saras's own name never counts | 1, 6 |
| `owner.email` | Your own email: briefings and notices go here | 1 |
| `owner.time_zone` | e.g. `Asia/Kolkata` | 1 |
| `meetings.max_minutes` | Saras leaves after this long (default 90) | 1 |
| `meetings.caption_language` | Meet caption language, e.g. `en-US` (only names and timing are relied on) | 1 |
| `meetings.alone_grace_seconds` | How long Saras waits before leaving once everyone else has gone (default 20) | 1 |
| `attendee.base_url` | Where your local Attendee runs (default `http://localhost:8000`) | 1 |
| `realtime.port` | Port for Saras's audio server (default 8765) | 1 |
| `realtime.public_url` | How Attendee inside Docker reaches Saras (default `ws://host.docker.internal:8765`) | 1 |
| `realtime.host` | Where Saras's audio server listens. Default `auto`: this computer only (`127.0.0.1`; on Linux Docker's private `docker0` bridge, so the bot can reach it). Never `0.0.0.0`: `saras doctor` fails on it. Nothing in Saras listens beyond this computer | 9 |
| `speech.gpu` | Modal GPU type, `T4` by default; switch to `L4` if replies take more than about 1 second | 2 |
| `speech.monthly_limit_usd` | `saras warm` refuses to start once this month's estimated GPU spend reaches it (default 25) | 2 |
| `speech.gpu_hourly_usd` | GPU price per hour, used only for that estimate (T4 default 0.59) | 2 |
| `speech.idle_seconds` | The GPU scales to zero this long after the last request (default 300) | 2 |
| `speech.modal_url` | Address of the deployed speech app; `saras warm` saves it, set only to override | 2 |
| `speech.languages` | languages your meetings use, e.g. `["en", "hi"]`: stops accented English being taken for another language (default `[]` = any) | 3 |
| `speech.whisper_model` | `large-v3-turbo` (default) or `large-v3` (better with accents, a little slower) | 3 |
| `brain.model` | Gemini model name (default `gemini-2.5-flash`) | 3 |
| `brain.fallback_model` | tried at once when the main model is busy (default `gemini-flash-lite-latest`; `""` turns it off) | 3 |
| `brain.quick_answers` | standup questions (update, today, yesterday, blockers) answered at once from `update.md`, and requests deferred at once (default `true`) | 3 |
| `brain.quick_acknowledge` | a short "Let me check." for other questions while the real answer is worked out (default `true`) | 3 |
| `brain.cost_cap_usd` | Per-meeting Gemini spend cap; past it Saras only defers, and the briefing says so (default 0.50) | 3 |
| `brain.max_chime_ins` | How many times per meeting Saras may speak up without being asked (default 3) | 3 |
| `brain.input_usd_per_mtok`, `brain.output_usd_per_mtok` | Gemini prices per million tokens, used only for the cost estimate (defaults 0.30 and 2.50) | 3 |
| `github.repos` | The only repos Saras reads, as `["owner/name", ...]`. Edit with `saras repos add\|remove\|list`. Activity in any other repo is ignored and never mentioned (default: none) | 4 |
| `github.user` | Your GitHub login. Found from the token when empty | 4 |
| `work.working_days` | Days the update counts, e.g. `["mon", "tue", "wed", "thu", "fri"]` (default Monday to Friday). On the first working day after a gap the update covers the whole gap | 4 |
| `work.context_days` | Days of activity and notes the brain sees (default 14; the context is kept under about 4,000 tokens) | 4 |
| `work.update_path` | Where `saras prepare` writes the update and Saras reads it (default `update.md`) | 4 |
| `keep_meetings` | Top-level key (above the `[owner]` table). Keep each meeting's record and audio after its briefing is sent. Default `false`: they are deleted once the briefing is sent. The briefing itself (with its transcript copy) is kept 30 days either way | 5 |
| `briefing.smtp_host`, `briefing.smtp_port` | Mail server (default `smtp.gmail.com`, port 465). Change only if you know why | 5 |
| `briefing.retry_minutes` | How long a failed send keeps retrying with backoff (default 30) | 5 |
| `briefing.keep_days` | Days the local copy of each briefing is kept (default 30) | 5 |
| `calendar.poll_minutes` | How often Saras reads its calendar (default 5; it also reads it when the daemon starts) | 6 |
| `calendar.prepare_lead_minutes` | Prepare the update this long before a meeting starts (default 60) | 6 |
| `calendar.warm_lead_minutes` | Start the speech GPU this long before a meeting starts (default 3) | 6 |
| `calendar.late_start_minutes` | If the daemon starts while a marked meeting is under way and younger than this, Saras joins at once; older, it is skipped and you get an email (default 10) | 6 |
| `calendar.horizon_hours` | How far ahead the calendar is read (default 48) | 6 |
| `calendar.calendar_id` | Which calendar to read; Saras's own (`primary`) unless you know why (default `primary`) | 6 |
| `ui.port` | Port of your page (default 8787). The page is served by `saras daemon` and answers on `127.0.0.1` only, so it opens on this computer and nowhere else. If the port is taken the daemon prints a warning and keeps attending meetings | 7 |
| `eval_capture` | Top-level key (above the `[owner]` table), also a checkbox on the Settings page. Lets `saras eval capture <meeting>` turn a kept meeting into a test scenario with every name replaced. Default `false`: the command refuses and nothing is kept for evals. It also needs `keep_meetings = true` | 8 |

### `.env` (secrets)

| Variable | What it is | Where to get it | Story |
| --- | --- | --- | --- |
| `ATTENDEE_API_KEY` | Lets Saras control your local Attendee | Section C1 | 1 |
| `SARAS_TEST_MEET_URL` | A Meet link you control, only for live tests | Any Meet you create | 1 (optional) |
| `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET` | Your Modal account (GPU for speech) | Section C3 | 2 |
| `SARAS_SPEECH_SECRET` | Shared secret between Saras and your Modal speech app. Any long random string | `python -c "import secrets; print(secrets.token_urlsafe(32))"` | 2 |
| `SARAS_TEST_VOICE`, `SARAS_TEST_CLIPS` | Your voice sample and a folder with `en.wav`, `hi.wav`, `ta.wav`, `no.wav`, only for live speech tests | Your own recordings | 2 (optional) |
| `GEMINI_API_KEY` | Gemini, the brain (paid tier) | Section C4 | 3 |
| `SARAS_TEST_GEMINI_MODEL` | Model for the live Gemini test, only if you want one other than the default | Any Gemini model name | 3 (optional) |
| `SARAS_GITHUB_TOKEN` | Read-only GitHub token for your activity (named so it never clashes with GitHub Actions' own `GITHUB_TOKEN`) | Section C5 | 4 |
| `SARAS_TEST_GITHUB_REPO` | `owner/name` of a repo for the live work-context test, only if you want to run it (also needs the token and `GEMINI_API_KEY`) | A repo your token can read | 4 (optional) |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` | Saras's Gmail account, for sending briefings | Section C6 | 5 |
| `BRIEFING_TO` | Where briefings go (defaults to `owner.email`) | Your address (or set `owner.email`) | 5 |
| `SARAS_GOOGLE_CLIENT_FILE` | Path to the Google OAuth client file (JSON, desktop app), for Saras's calendar | Section C7 | 6 |
| `SARAS_TEST_CALENDAR_MEET` | The Meet link of a test event Saras's account is invited to, only for the live calendar test (also needs `SARAS_GOOGLE_CLIENT_FILE` and `saras calendar connect`) | A test event you create | 6 (optional) |

Other environment variables you normally don't need: `SARAS_GEMINI_BASE_URL` and `SARAS_GITHUB_API_URL` (point `saras doctor` and `saras init` at fake services; used only by the CI quick-start check), `SARAS_CONFIG` (use a different `saras.toml`), `SARAS_STATE_DIR` (where Saras keeps its local data, including your notes in `notes.db`).

---

## C. Accounts, in the order you'll need them

### C1. Attendee (Story 1): joins the meetings

1. Start it: `saras attendee up` (Docker Desktop must be running).
2. Open `http://localhost:8000`, create an account, then create an **API key**.
3. Put it in `.env` as `ATTENDEE_API_KEY`.

Full details and troubleshooting: `docs/attendee.md`.

### C2. A Google account for Saras (Stories 1, 5, 6)

Create a **free Gmail account** for Saras, e.g. "Saras, Ada's assistant". Google may ask for a phone number.

- **Joining Meet:** Saras joins as a **guest**, and someone in the meeting clicks Admit. (Signing the bot in to Meet needs a paid Google Workspace account on your own domain, per Attendee's docs; without one, guest is the mode.)
- **Calendar:** you invite this account to meetings you want Saras at (Story 6).
- **Email:** briefings are sent from it (Story 5).

### C3. Modal (Story 2): free GPU for speech

1. Sign up at modal.com (Starter plan, $0).
2. **Add a card**: it raises the free credit from $5 to $30 a month. It isn't charged as long as you stay inside the credit.
3. **Set a workspace spending limit** (Settings → Usage and billing) so nothing beyond the free credit can ever be charged. Saras's own budget guard stops at $25 too.
4. `pip install -e ".[modal]"`, run `modal token new`, then copy the token id and secret into `.env`.
5. Add `SARAS_SPEECH_SECRET` to `.env` (a long random string, see the table above).
6. Record your voice sample: 10 to 30 seconds of you talking normally, no background noise, WAV or MP3. Then `saras voice set <file>` and `saras voice test "Hello"`.
7. Before a meeting: `saras warm` (about 3 minutes ahead); `saras cool` stops it; `saras usage` shows the month. Full details: `docs/speech.md`.

No GPU or Modal account? `--local` (`pip install -e ".[local]"`) runs speech on your laptop with a generic voice.

### C4. Gemini (Story 3): the brain

1. aistudio.google.com → **Get API key**.
2. **Turn on billing** for that Google Cloud project (paid tier), so your meeting content isn't used for training. Expect a few dollars a month at most.
3. In Google Cloud → Billing → Budgets, set a **low budget alert** (e.g. $5).
4. Put the key in `.env` as `GEMINI_API_KEY`.
5. Saras speaks what is in **`update.md`** (Story 4 writes it for you, see C5; you can also write it by hand). Anything it should know or do goes in a note: `saras note "if the deploy comes up, say infra is blocking it"`. Then `saras attend <meet-url> --guest`. Details: `docs/brain.md`.

### C5. GitHub token (Story 4): your work activity

1. github.com → Settings → Developer settings → **Fine-grained tokens** → Generate.
2. Repository access: **only the repos Saras should read**.
3. Permissions, all **read-only**: Contents, Pull requests, Issues, Metadata.
4. Put it in `.env` as `SARAS_GITHUB_TOKEN`, then `saras repos add owner/name` for each repo.
5. Organisation repos may need the organisation to approve the token.
6. Day to day (details in `docs/work-context.md`):
   - `saras note "..."` adds a note; `saras note --blocker "..."` adds a blocker that stays until `saras note --clear <id>`; `saras notes` lists them.
   - `saras prepare` writes your Yesterday / Today / Blockers update to `update.md` (`--for 10:00` waits and prepares an hour before). Edit the file if you like: Saras speaks whatever is in it, and `prepare` won't overwrite your edits (`--force` does).
   - `saras context` prints what the brain will know about your work.

### C6. Gmail app password (Story 5): sending briefings

1. Sign in as **Saras's** Google account → myaccount.google.com → Security → turn on **2-Step Verification**.
2. Security → **App passwords** → create one for "Mail".
3. In `.env`: `GMAIL_ADDRESS` (Saras's address), `GMAIL_APP_PASSWORD` (the 16-character password, never your normal Google password), `BRIEFING_TO` (your address; `owner.email` is used when empty).
4. Check it: `saras briefing resend latest` after a meeting, or run `pytest tests/test_briefing_live.py` with the three variables set (it sends one sample briefing). If sending fails, Saras retries for 30 minutes and always keeps the briefing in `~/.saras/briefings/`; `saras briefing resend <meeting>` sends it again.

### C7. Google Calendar (Story 6): automatic joining

1. console.cloud.google.com → create a project (free) → enable the **Google Calendar API**.
2. APIs and services → Credentials → **OAuth client ID** → type **Desktop app** → download the JSON file.
3. Put its path in `.env` as `SARAS_GOOGLE_CLIENT_FILE`.
4. Open the **OAuth consent screen** for the project, choose *External*, and add **Saras's own Google account** as a test user (an app in testing mode only lets listed test users sign in). Without this, Google refuses the sign-in.
5. Run `saras calendar connect`. A browser opens; sign in as **Saras's** account (not yours) and allow calendar access. Saras keeps only a refresh token, in `~/.saras/google-calendar-token.json` (readable only by you), and never logs it. To disconnect, delete that file and remove Saras at myaccount.google.com/permissions.
6. Invite **Saras's account** to a meeting that has a Google Meet link. Check with `saras upcoming` after the daemon's first calendar read.
7. Leave `saras daemon` running (it needs `ATTENDEE_API_KEY`, `GEMINI_API_KEY` and, for briefings and skip notices, the Gmail variables from C6). Your computer must be on at meeting times: `saras service install` starts Saras at login and Saras keeps the computer awake around meetings (section C10).

Day to day: `saras upcoming` (what Saras will attend, or skipped and why), `saras schedule <meet-url> 10:30` (a meeting you cannot invite Saras to; times are in your `owner.time_zone`), `saras skip <code|title|next>`. Meetings on Zoom or Teams are skipped and you get a short email. Of two overlapping meetings Saras attends the one that starts first and emails you about the other.

### C8. Your page and live controls (Story 7): nothing new to sign up for

1. Build the page once: `cd ui && npm install && npm run build` (needs Node.js, see section A).
2. Run `saras daemon`. It prints `Your page: http://localhost:8787`. Open it on the same computer. It never listens on the network; to reach it from your phone use a private network such as Tailscale (`docs/phone-access.md`), and never expose it to the internet.
3. Pages: **Upcoming** (skip, join signed in or as a guest, notetaker-only), **Live** (Pause, Stop notes, Leave), **Update** (edit, regenerate, cancel), **Notes**, **Voice** (record in the browser or upload, quality check, "hear it"), **Briefings** (last 30 days), **Settings** (repos, display names, chime-ins, GPU and Gemini budgets, keep-meetings). Settings are written to `saras.toml`; restart the daemon for them to apply.
4. An hour before each meeting you get an **"update ready" email** with the text and a link to the Update page. Saras speaks that update unless you edit or cancel it. It is sent from Saras's Gmail (C6); without Gmail it is skipped.
5. During a meeting, from the page, the terminal (`saras pause`, `saras resume`, `saras stop-notes`, `saras leave`), the meeting chat (`saras pause`, `saras resume`, `saras stop notes`, `saras leave`; only from the names in `owner.display_names`), or out loud ("Saras, pause"; "Saras, stop taking notes"; "Saras, you can leave"). **Anyone** in the meeting can tell Saras to stop recording or to leave, and it does so and says so in the briefing; pause and resume obey only you.
6. Hearing your voice back ("Hear it") needs Modal set up (C3). Saving a voice sample from the page needs the Modal token too.

### C9. Evals (Story 8): nothing new to sign up for

1. `saras eval --fake` is free and needs no keys; it runs on every pull request in CI. Run it yourself any time.
2. `saras eval` (real Gemini, text only) needs `GEMINI_API_KEY` (C4) and costs a few cents. Run it by hand before and after changing prompts or rules.
3. `saras eval --audio` voices the speakers with Kokoro (`pip install -e ".[local]"`) and runs the full pipeline on Modal (C3). It costs GPU minutes from your free credit and refuses to start if it would take the month past `speech.monthly_limit_usd`. `--audio --local` uses laptop models instead.
4. Reports (Markdown and HTML) are written to `evals/reports/`, each compared with the previous run of the same kind.
5. Optional: turn on `eval_capture` (and `keep_meetings`) only if you want real meetings turned into scenarios. Captured drafts land in `evals/captured/` with every participant name replaced; you mark the expected actions yourself. Turn both off again afterwards; with `eval_capture` off the command refuses.

See `docs/evals.md`.

### C10. Local install (Story 9): nothing new to sign up for

1. `./setup.sh` / `.\setup.ps1` once, then `saras init`: it asks for each account above in order, with a link and a one-line reason, **checks every answer as you enter it**, lets you skip a step and come back (`saras init --only gemini`, `saras init --list`, `saras init --redo`), and remembers where you were. Progress is kept in `~/.saras/init-progress.json`.
2. `saras doctor` checks Docker and Attendee, Saras's Google sign-in, calendar access, Modal (and the month's GPU estimate), Gemini, Gmail, GitHub, the voice sample, disk space, that nothing listens beyond this computer, and whether the computer will stay awake for the next meeting. Each problem comes with its fix. It exits with 1 when something fails.
3. `saras service install` starts `saras daemon` when you log in (Task Scheduler on Windows, a systemd user service on Linux, launchd on macOS; no administrator rights). `saras service status` and `saras service uninstall` (which also stops it).
4. Keep-awake is automatic while `saras daemon` runs: from 10 minutes before a meeting until it is over the computer is stopped from sleeping (Windows `SetThreadExecutionState`, Linux `systemd-inhibit`, macOS `caffeinate`), and released afterwards. If the computer was off and a meeting was missed you get a short email.
5. `saras update` pulls the latest code, reinstalls and migrates; `saras.toml`, `.env` and your notes are kept, and a safety copy is saved in `~/.saras/backups/` first. `saras backup [file]` and `saras restore <file> [--force]` save and bring back notes, settings and the voice-sample record, never keys.
6. Phone access is optional and not built in: `docs/phone-access.md` (Tailscale).
7. The repo is under the MIT licence (`LICENSE`). To let others clone it, make the repository public or add them as collaborators; confirm the licence before release.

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

- After Story 7: run `saras daemon`, open the page, edit the update, record your voice and press Hear it. In a live meeting press Pause, Resume, Stop notes and Leave (or use the CLI, chat or voice).
- After Story 6: `saras upcoming` lists the invited meeting; the day before, leave `saras daemon` running and watch it prepare an hour ahead, warm the GPU three minutes ahead and join on time.
- After Story 4: `saras note "test"`, `saras repos add owner/name`, `saras prepare`, then read `update.md` and `saras context`.
- After Story 3: `saras attend <meet-url> --guest` with a short `update.md`; it prints the cost and reply latency when it leaves.
- After Story 1: `saras test-call <meet-url> --guest` (someone admits Saras).
- After Story 9: `saras doctor` checks every item above and says how to fix anything missing.
