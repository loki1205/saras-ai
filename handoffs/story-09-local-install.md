# Handoff: Saras, Story 9 (Local Install and Setup)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-09-local-install.md and build Story 9 on top of Stories 1 to 8. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** Saras is a **local app**. Anyone can clone the repo, run one setup command, answer a short wizard with their own accounts, and have their own Saras running on their own computer. No server, no hosting.

**The test that proves it:** on a clean Windows machine (and a clean Linux one), following only the README's quick start, a new user goes from `git clone` to Saras attending a test Meet call, and `saras doctor` shows everything green.

Budget: about 10 hours. Free.

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Where it runs | **The owner's own computer.** No cloud server. Only speech runs remotely, on the owner's own Modal account |
| Whose accounts | **Every user brings their own**: a Google account for their Saras, Modal, Gemini (paid tier), a GitHub token, a Gmail app password. Nothing is shared with the author, and nothing in the code refers to any particular person (see `handoffs/README.md`) |
| Platforms | **Windows** (with WSL2 and Docker Desktop) and **Linux** are fully supported and tested. **macOS** is best effort: Attendee's Chrome bot is built for Intel/AMD and runs under emulation on Apple Silicon, which may be slow; `saras doctor` warns about it |
| Install | `git clone`, then one command: `./setup.sh` (Linux, WSL) or `setup.ps1` (Windows). It checks Python 3.12, Docker and ffmpeg, creates a virtual environment, installs Saras, pulls the pinned Attendee images, and creates `.env` from `.env.example` |
| First-run wizard | `saras init` asks, one step at a time, with a link and a one-line explanation for each: your name and how you appear in meetings, your email for briefings, time zone, Saras's Google account (sign-in for Meet and calendar), Gmail app password, Gemini key, Modal token, GitHub token and repos, and your voice sample. **Each step is checked as it is entered** (a test call to the service) and can be skipped and finished later |
| Health check | `saras doctor` checks Docker and Attendee, Saras's Google sign-in, calendar access, Modal (and the month's GPU estimate), Gemini, Gmail, GitHub, the voice sample, disk space, and whether the computer will stay awake for the next meeting. Each problem comes with the fix |
| Start on login | Optional, offered by `saras init`: `saras daemon` starts when the user logs in (Windows Task Scheduler, systemd user service on Linux, launchd on macOS). `saras service install | uninstall | status` |
| Keeping awake | While a meeting is due within 10 minutes or under way, Saras **stops the computer from sleeping** (Windows `SetThreadExecutionState`, `systemd-inhibit` on Linux, `caffeinate` on macOS), and releases it afterwards |
| Missed meetings | If the computer was off or asleep and Saras missed a meeting, the owner gets a short email afterwards saying so |
| Phone access | **Optional and documented, not built in**: `docs/phone-access.md` explains using Tailscale (free) to open the review page from a phone. Saras itself never listens beyond localhost |
| Updates | `saras update` pulls the latest code, reinstalls, and runs any data migrations; settings and notes are kept |
| Backup | `saras backup` and `saras restore` for notes, settings and the voice sample reference (not secrets) |
| CI | Tests on Linux and Windows for every PR; the README quick start is followed by a CI job on a clean Linux runner up to `saras doctor` (with fake services) |
| Licence | MIT, unless the owner chooses otherwise before release |

## 3. Features

- `setup.sh`, `setup.ps1`, `.env.example`.
- `saras init` wizard with per-step checks and resume.
- `saras doctor`.
- `saras service install | uninstall | status`.
- Keep-awake around meetings.
- Missed-meeting email.
- `saras update`, `saras backup`, `saras restore`.
- `docs/`: quick start, account setup guides (Google account for Saras, Modal with a spending limit, Gemini paid tier and budget alert, GitHub fine-grained token, Gmail app password), phone access with Tailscale, troubleshooting.
- README quick start that a new user can follow without help.
- `LICENSE`.

## 4. Build order

1. `.env.example` and the setup scripts.
2. `saras doctor` (it is used by everything after).
3. `saras init`, step by step, each with its check.
4. Service install for Windows and Linux, then macOS.
5. Keep-awake and the missed-meeting email.
6. `saras update`, `backup`, `restore`.
7. Docs and README quick start.
8. CI: Windows and Linux tests, and the clean-runner quick-start job.

## 5. Definition of done

- [ ] On a clean Windows machine, the README quick start gets a new user to `saras doctor` all green and a test call attended
- [ ] The same on a clean Linux machine; CI follows the quick start on a clean runner
- [ ] `saras init` checks every key or sign-in as it is entered and can resume where the user left off
- [ ] `saras doctor` catches each missing or broken piece and says how to fix it
- [ ] With the service installed, `saras daemon` runs after logging in, and stops cleanly on uninstall
- [ ] The computer does not sleep while a meeting is due or under way, and sleeps normally otherwise
- [ ] A meeting missed because the computer was off produces a short email
- [ ] `saras update` keeps settings and notes
- [ ] No name, email or account of the author appears anywhere in the code or defaults
- [ ] Nothing listens beyond localhost

## 6. Not in this story

- A hosted or multi-user version
- Installers (`.exe`, `.dmg`) or app stores
- Running Saras on a server (possible later; the Oracle free server is an option)

## 7. Owner setup needed

- Make the repo public, or add people as collaborators, so others can clone it.
- Confirm the licence (default MIT).
