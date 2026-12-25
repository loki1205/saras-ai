<p align="center"><img src="docs/images/hero.jpg" alt="Saras answering in a Google Meet standup, with its live page on a phone" width="100%"></p>

<h1 align="center">Saras</h1>

<p align="center"><b>Your AI stand-in for standups.</b><br>
It joins the Google Meet call, gives your update in your own cloned voice, answers questions about your work,<br>
never promises anything on your behalf, and emails you what you missed.</p>

<p align="center">
<a href="#quick-start">Quick start</a> ·
<a href="#watch-it">Watch it</a> ·
<a href="#see-it-in-action">See it in action</a> ·
<a href="#how-it-works">How it works</a> ·
<a href="docs/demo.md">Run the demo</a> ·
<a href="OWNER-SETUP.md">Every setting</a>
</p>

---

Saras (सरस) is a local app: it runs on your own computer, with your own accounts, and costs a few dollars a month
at most (Gemini's paid tier; the GPU fits in Modal's free monthly credit). Clone it, run the setup, and it is yours.

## Watch it

[![Watch Saras in a real standup](docs/images/video-thumb.jpg)](docs/videos/saras-demo.mp4)

<sub>A real Google Meet standup: two teammates ask questions, Saras answers in a cloned voice and defers the
deadline question. Click to play.</sub>

## What it does

- **Joins your meetings.** Invite Saras's Google account to a Google Meet call (or schedule one by link) and it joins on
  time, introduces itself as your AI assistant, and follows every speaker.
- **Gives your update in your voice.** It prepares the update an hour ahead from your GitHub activity and your notes
  (`saras note "..."`), and speaks it in a voice cloned from a short recording of you.
- **Answers questions about your work**, including ones that don't use your name ("what's he on today?"). The usual
  standup questions are answered instantly from clips voiced ahead of time.
- **Never commits for you.** Deadlines, tasks and decisions get "Good question. I'll pass that on to you and get back
  to them", and land at the top of your briefing.
- **Knows its place.** It stays quiet when the talk is between others, stops when someone talks over it, chimes in at
  most a few times, and becomes a silent notetaker if you join the call yourself.
- **Emails you a briefing** two minutes after the call: what needs you, a summary, everything it said and why, others'
  action items, and the full transcript attached.
- **Lets you take over at any time:** pause it, stop the notes or make it leave, from its local page, your phone, the
  meeting chat or out loud ("Saras, you can leave").

## See it in action

### A rehearsal of the demo standup

`saras demo --rehearse` plays a scripted standup against Saras in a simulated call with the real call's timing problems
(late captions, a drifting audio clock, its own voice coming back), using the real Gemini brain. The standup questions
come back in about 0.1 s from clips voiced ahead; the request to commit to Friday is deferred.

<img src="docs/images/terminal.jpg" alt="saras demo --rehearse: every question answered, REHEARSAL PASSED" width="100%">

### The briefing in your inbox

<img src="docs/images/briefing.jpg" alt="The briefing email: Needs you, Summary, What Saras said, Others' action items" width="62%">

### Its own page, on your computer and your phone

Upcoming meetings (skip one, choose how Saras joins, make it notetaker-only), the update it will give (edit, regenerate
or cancel it), your notes and blockers, and a live view of the call with **Pause**, **Stop notes** and **Leave**.

<img src="docs/images/pages.jpg" alt="Upcoming, Update, Notes and Live pages" width="100%">

<img src="docs/images/phones.jpg" alt="The Live, Upcoming and Briefing pages on a phone" width="100%">

<sub>Screenshots of Saras's real page and email, from a local run with sample meetings and notes. The terminal is a
condensed `saras demo --rehearse` run.</sub>

## How it works

```mermaid
flowchart LR
    Meet["Google Meet call"] <--> Attendee["Attendee bot<br/>(Docker, your computer)"]
    Attendee -- "call audio + captions" --> Saras["Saras<br/>(your computer)"]
    Saras -- "your cloned voice" --> Attendee
    Saras <--> GPU["Whisper + Chatterbox<br/>(Modal GPU, scales to zero)"]
    Saras <--> Gemini["Gemini Flash<br/>(what to say)"]
    Work["GitHub activity + your notes"] --> Saras
    Saras --> Mail["Briefing email (Gmail)"]
```

| Part | Choice | Runs on |
| --- | --- | --- |
| Joining calls | [Attendee](https://github.com/attendee-labs/attendee), self-hosted in Docker | Your computer (or a free GitHub Codespace) |
| Speech to text | Whisper large-v3-turbo (faster-whisper) | Modal T4 GPU, free monthly credit |
| Your voice | Chatterbox Turbo, cloned from a 15-25 s recording | Modal T4 GPU, free monthly credit |
| Thinking | Gemini Flash, paid tier | Google API, fractions of a cent per meeting |
| Who said what | Google Meet's own captions | Free |
| Briefing | Gmail SMTP | Free |
| Local page | FastAPI + React, on `localhost:8787` | Your computer |

Saras listens only to the meetings it is sent to, keeps its data on your computer, and its page answers only on
localhost. A budget guard stops the GPU before Modal's free credit runs out, and a per-meeting cap limits Gemini spend.

## Quick start

You need Python 3.12, Docker, ffmpeg, and accounts for Gemini, Modal and a Gmail for Saras.
[OWNER-SETUP.md](OWNER-SETUP.md) lists every account, setting and secret in one place.

```bash
git clone https://github.com/loki1205/saras-ai && cd saras-ai
./setup.sh                  # Windows: .\setup.ps1 — installs Saras, builds Attendee, creates .env and saras.toml
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
saras attendee up           # starts Attendee and makes its API key
saras init                  # a short wizard, one account at a time; skip and resume any time
saras voice set my-voice.m4a
saras doctor                # everything green? if not, each problem comes with its fix
saras attend https://meet.google.com/abc-defg-hij --guest
```

Step-by-step guides, from a fresh computer to Saras joining meetings on its own:

| Your computer | Guide |
| --- | --- |
| Windows 10 or 11 | [docs/setup/windows.md](docs/setup/windows.md) |
| macOS (Intel or Apple Silicon) | [docs/setup/mac.md](docs/setup/mac.md) |
| Linux (and WSL) | [docs/setup/linux.md](docs/setup/linux.md) |
| Any, in the browser | [GitHub Codespaces](docs/codespaces.md): a free Intel machine; best on Apple Silicon Macs |

Attendee's bot runs a Chrome built for Intel. On Apple Silicon Macs it is translated and can drop audio, so run the
bots in a Codespace there.

## Try the demo

A 1-2 minute scripted standup: two pretend teammates join as bots and ask questions; Saras answers for real.

```bash
saras demo --rehearse                               # 2 minutes, no meeting: must say REHEARSAL PASSED
saras demo https://meet.google.com/abc-defg-hij     # checks everything, starts the GPU, then runs it live
```

Admit Saras, Priya and Arjun when the terminal says so. Details and the script: [docs/demo.md](docs/demo.md).

## Everyday commands

| Command | What it does |
| --- | --- |
| `saras daemon` | Runs in the background: accepts invites, prepares, joins, emails briefings |
| `saras service install` | Starts the daemon when you log in |
| `saras note "..."` · `saras note --blocker "..."` | Tell Saras something for your next update |
| `saras prepare` | Write today's `update.md` (Yesterday / Today / Blockers) from GitHub and your notes |
| `saras upcoming` · `saras skip next` | What Saras will attend; skip one |
| `saras attend <meet-link> --guest` | Send Saras into a call now |
| `saras chat` | Talk to Saras's brain by typing: no meeting, no GPU |
| `saras briefing show latest` | The last briefing |
| `saras warm` · `saras cool` · `saras usage` | Start or stop the GPU; this month's spend |
| `saras eval --fake` | ~30 scripted standups with rule checks (what CI runs) |
| `saras update` · `saras backup` · `saras restore` | Keep up to date; save and restore notes and settings |

The local page is at http://localhost:8787 while the daemon runs.

## Documentation

[Accounts](docs/accounts.md) · [Attendee](docs/attendee.md) · [Speech and voice](docs/speech.md) ·
[The brain](docs/brain.md) · [Work context](docs/work-context.md) · [Auto-join](docs/auto-join.md) ·
[Briefing](docs/briefing.md) · [Live controls](docs/live-controls.md) · [Phone access](docs/phone-access.md) ·
[Evals](docs/evals.md) · [Troubleshooting](docs/troubleshooting.md)

## How it was built

Saras was planned as nine stories (joining layer, speech, brain, work context, briefing, auto-join, review page,
evals, local install), each built from a handoff in [`handoffs/`](handoffs/README.md) and merged when its tests passed.
Over 500 tests run on Linux, macOS and Windows, including two end-to-end rehearsals of the demo in a simulated meeting.

## Licence

MIT, see [LICENSE](LICENSE).
