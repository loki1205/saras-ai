# Saras

An AI stand-in for meetings you can't attend. Saras joins the call as your assistant, follows every speaker, speaks in your cloned voice when the meeting turns to you, and emails you a briefing afterwards.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA
- Saras is a **local app**: it runs on your own computer. Anyone can use it by cloning this repo and running the setup with their own accounts (see `docs/quick-start.md`).
- **Setting it up:** `OWNER-SETUP.md` lists every account, setting and secret in one place.
- Stories are planned one at a time and built from handoffs: see `handoffs/README.md`.

## What it does (v1)

- Joins Google Meet, Zoom or Teams calls you've marked, and introduces itself as your AI assistant ("Saras, <your name>'s AI assistant")
- Gives your update when it's your turn or someone asks, prepared from your GitHub activity and your notes (`saras note`)
- Answers questions about your work, including ones that don't use your name
- Defers politely when unsure, never agrees to deadlines, tasks or decisions
- Stops talking when interrupted
- Emails you a summary, action items and follow-ups after the call (`saras briefing show|resend`)

## What it doesn't do (v1)

Phone calls, video or an avatar, live suggestions to you, or anything outside your work.

## Stack

| Part | Choice | Runs on |
| --- | --- | --- |
| Joining calls | Attendee, self-hosted in Docker | Your own computer |
| Pipeline | Pipecat (Python) | Your own computer |
| Speech-to-text | Whisper | Modal T4 GPU (free credits) |
| Your voice | Chatterbox Turbo, cloned | Modal T4 GPU (free credits) |
| Dev voice | Kokoro | Laptop CPU |
| Thinking | Gemini Flash, paid tier | Google API |
| Briefing | Gmail SMTP | Free |

## Setup guides

Step by step, from a fresh computer to Saras joining your meetings on its own, with a check at the end of each stage:

| Your computer | Guide |
| --- | --- |
| Windows 10 or 11 | [docs/setup/windows.md](docs/setup/windows.md) |
| macOS (Intel or Apple Silicon) | [docs/setup/mac.md](docs/setup/mac.md) |
| Linux (and WSL) | [docs/setup/linux.md](docs/setup/linux.md) |

Every account, setting and secret is listed in [OWNER-SETUP.md](OWNER-SETUP.md).

## Quick start

Saras runs on your own computer, with your own accounts. Already know your way around? The short version is below; the full walkthrough is in the setup guides above.

```bash
git clone <this repo> && cd saras-ai
./setup.sh                  # Windows: .\setup.ps1. Checks Python 3.12, Docker and ffmpeg; installs Saras; builds Attendee; creates .env and saras.toml
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
saras attendee up
saras init                  # a short wizard: one account at a time, each checked as you enter it; skip and resume any time
saras doctor                # everything green? if not, each problem comes with its fix
saras test-call https://meet.google.com/abc-defg-hij --guest
saras service install       # start Saras when you log in
```

Windows, macOS and Linux are supported, and the tests run on all three. On Apple Silicon Macs, Attendee's Chrome bot runs under emulation, which may be slow. Account guides: `docs/accounts.md`. Phone access (optional, via Tailscale): `docs/phone-access.md`. Problems: `docs/troubleshooting.md`.

Saras keeps your computer awake while a meeting is due within 10 minutes or under way, and emails you if a meeting was missed because the computer was off. `saras update` pulls the latest code and keeps your settings and notes; `saras backup` and `saras restore` save and bring back notes, settings and the voice-sample record (never keys). Saras never listens beyond your computer.

## Joining layer (Story 1)

```bash
saras test-call https://meet.google.com/abc-defg-hij       # see docs/attendee.md for Attendee details
pytest                                                     # no network, uses a fake Attendee
```

Commands: `saras join <url> [--guest]`, `saras say <wav>`, `saras leave`, `saras test-call <url>`, `saras attendee up|down`.

## Speech (Story 2)

```bash
saras voice set my-voice.wav && saras warm      # see docs/speech.md for Modal setup
saras echo-call https://meet.google.com/abc-defg-hij [--local]
saras cool                                       # stop the GPU now; `saras usage` shows the month's spend
```

## The brain (Story 3)

```bash
saras attend https://meet.google.com/abc-defg-hij --guest         # see docs/brain.md
```

## Work context (Story 4)

```bash
saras repos add owner/name       # the only repos Saras reads (token: SARAS_GITHUB_TOKEN, read-only)
saras note "if the deploy comes up, say infra is blocking it"
saras note --blocker "waiting on the API keys"   # stays until: saras note --clear <id>
saras prepare [--for 10:00]      # writes update.md (Yesterday / Today / Blockers); `saras context` shows what the brain knows
```

See `docs/work-context.md`.

## Calendar and auto-join (Story 6)

Invite Saras's Google account to a Google Meet meeting and leave `saras daemon` running. Saras accepts the invite, prepares the update an hour ahead, warms the GPU three minutes ahead, joins on time, takes part, leaves and emails the briefing. If you join the meeting yourself, Saras becomes a silent notetaker.

```bash
saras calendar connect          # once: sign in as Saras's Google account (see OWNER-SETUP.md, C7)
saras daemon                    # keep it running; jobs survive a restart
saras upcoming                  # what Saras will attend, and what it skipped and why
saras schedule <meet-url> 10:30 # a meeting you cannot invite Saras to
saras skip <code|title|next>    # do not attend one meeting
```

See `docs/auto-join.md`.

## Email briefing (Story 5)

At the end of `saras attend` the briefing is built from the meeting record, saved in `~/.saras/briefings/` and emailed from Saras's Gmail: **Needs you**, summary, what Saras said, others' action items, with the full transcript attached. Always English; sent within about 2 minutes.

```bash
saras briefing show [meeting|latest]     # print it
saras briefing resend [meeting|latest]   # send it again (a failed send retries for 30 minutes first)
```

See `docs/briefing.md`.

## Evals (Story 8)

```bash
saras eval --fake            # free: ~30 scripted standups, scripted fake LLM, rule checks (what CI runs)
saras eval                   # real Gemini, text only (a few cents); also judges whether replies answer the question
saras eval --audio           # voiced speakers through the full pipeline on Modal (refused if it would pass the GPU budget)
saras eval capture <meeting> # turn a kept meeting into a scenario draft, names replaced (needs eval_capture on)
```

Reports with a comparison to the previous run land in `evals/reports/`. See `docs/evals.md`.

## Local install (Story 9)

`setup.sh` / `setup.ps1`, `saras init`, `saras doctor`, `saras service install|uninstall|status`, `saras update`, `saras backup`, `saras restore`. See `docs/quick-start.md`.

## Licence

MIT, see `LICENSE`.

## Stories

| # | Story | Phase | Hours |
| --- | --- | --- | --- |
| 1 | Joining layer | 1. Core | 25 |
| 2 | Speech on Modal | 1. Core | 25 |
| 3 | Conversation brain | 1. Core | 35 |
| 4 | Work context | 1. Core | 20 |
| 5 | Email briefing | 1. Core | 10 |
| 6 | Calendar and auto-join | 2. Daily use | 15 |
| 7 | Review page and voice setup | 2. Daily use | 15 |
| 8 | Evals | 2. Daily use | 15 |
| 9 | Local install and setup | 2. Daily use | 10 |


**Demo:** `saras demo <meet-link>` runs a scripted 1-2 minute standup with pretend teammates and Saras answering for real. See [docs/demo.md](docs/demo.md). On an Apple Silicon Mac, run it in a free GitHub Codespace: [docs/codespaces.md](docs/codespaces.md).
