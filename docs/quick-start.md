# Quick start

From `git clone` to Saras attending a test Meet call. About 30 minutes, most of it waiting for Docker to build.

For a full walkthrough for your system, with a check at each step, see the setup guides: [Windows](setup/windows.md) · [macOS](setup/mac.md) · [Linux](setup/linux.md).

Saras runs on **your own computer**. Nothing is hosted for you and nothing is shared with the author: you bring your own accounts (see `docs/accounts.md`).

| Works on | Notes |
| --- | --- |
| Windows 10/11 with Docker Desktop (WSL2 backend) | Fully supported |
| Linux | Fully supported |
| macOS | Supported. On Apple Silicon, Attendee's Chrome bot is built for Intel/AMD and runs under emulation, which can be slow; `saras doctor` warns about it |

## 1. Install

You need Python 3.12 or newer, git, Docker and ffmpeg. The setup script checks them and tells you how to get any that are missing.

**Linux, or WSL on Windows:**

```bash
git clone https://github.com/<owner>/saras-ai.git && cd saras-ai
./setup.sh
source .venv/bin/activate
```

**Windows (PowerShell):**

```powershell
git clone https://github.com/<owner>/saras-ai.git; cd saras-ai
.\setup.ps1
.\.venv\Scripts\Activate.ps1
```

(If PowerShell refuses to run the script: `Set-ExecutionPolicy -Scope Process Bypass`, then run it again.)

The script creates a virtual environment, installs Saras, builds the pinned Attendee images, and creates `.env` and `saras.toml` for you. It is safe to run again.

## 2. Start Attendee and answer the wizard

```
saras attendee up
saras init
```

`saras init` goes one step at a time. Each step has a link and a one-line reason, and **checks what you enter right away** with a real test call. You can skip any step (press Enter) and finish it later with `saras init --only <step>`; `saras init` on its own carries on where you left off. `saras init --list` shows the steps.

| Step | What it asks |
| --- | --- |
| `you` | your name, how you appear in meetings, your email, time zone |
| `attendee` | the API key from http://localhost:8000 (Settings, API Keys) |
| `google` | Saras's Google account: OAuth client file, then a browser sign-in |
| `gmail` | Saras's Gmail address and app password |
| `gemini` | Gemini API key |
| `modal` | Modal token id and secret |
| `github` | read-only GitHub token and the repos Saras may read |
| `voice` | a 10 to 30 second recording of your voice |
| `service` | start Saras when you log in |

How to create each account, with the settings that keep it free or capped: `docs/accounts.md`.

## 3. Check everything

```
saras doctor
```

Each line is `ok`, `warn` or `FAIL`. Every problem comes with the fix. Run it again until everything is green.

## 4. Try a call

Create a Google Meet at https://meet.google.com/new and:

```
saras test-call https://meet.google.com/abc-defg-hij --guest
```

Someone in the meeting clicks **Admit**. Then the real thing:

```
saras attend https://meet.google.com/abc-defg-hij --guest      # one meeting by hand
saras daemon                                                   # or: invite Saras's Google account to meetings and leave it running
```

## 5. Keep it running

Saras has to be running, and the computer awake, at meeting time.

```
saras service install     # saras daemon starts when you log in
saras service status
```

While a meeting is due within 10 minutes, or under way, Saras stops the computer from sleeping and lets it sleep again afterwards. If the computer was off and a meeting was missed, you get a short email.

## Everyday commands

| Command | What it does |
| --- | --- |
| `saras doctor` | check everything, with fixes |
| `saras init [--only STEP]` | the wizard, or one step of it |
| `saras service install \| uninstall \| status` | start on login |
| `saras update` | pull the latest code, reinstall, migrate. Settings and notes are kept |
| `saras backup [file]` / `saras restore <file>` | notes, settings and the voice-sample record (never keys) |

Phone access to your review page: `docs/phone-access.md`. Trouble: `docs/troubleshooting.md`.
