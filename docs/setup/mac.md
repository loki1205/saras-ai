# Saras setup guide: macOS

Six stages take Saras from this repo to joining your standups on its own. Each stage ends with a check, so you know it works before moving on. Stages 1 and 2 take about an hour; the rest can be done one at a time over a few days. Other systems: [Windows](windows.md) · [Linux](linux.md).

Any recent macOS, Intel or Apple Silicon. Everything runs in the **Terminal** app, from the `saras-ai` folder.

**Apple Silicon (M1 to M4):** the part that joins meetings (Attendee) is built for Intel processors and runs under emulation on these Macs. It works, but it may be slow; Stage 2 is where you find out. Intel Macs have no such issue.

| Stage | You get | Time |
| --- | --- | --- |
| 1. Install | Saras on your computer | 30 min |
| 2. First call | Saras joins a Meet as a guest and plays a sound | 30 min |
| 3. Your voice | Saras hears the call and speaks in your voice | 30 min |
| 4. Taking part | Saras gives your update and answers questions | 30 min |
| 5. Briefings | An email after every meeting | 15 min |
| 6. On its own | Invite Saras to a meeting and it handles everything | 30 min |

Saras runs on **your own computer** with **your own accounts**; nothing is shared with anyone. `saras init` asks for each account in turn and tests it as you type it, so a mistake shows up straight away. `saras doctor` checks the whole setup at any time and says how to fix anything that is wrong. Every setting and secret is listed in [OWNER-SETUP.md](../../OWNER-SETUP.md).

**What it costs:** Saras, Attendee and the speech models are free and open source. Speech runs on Modal's free monthly credit, and Gemini costs a few cents per meeting. Docker Desktop is free for personal use and small companies; larger companies need a paid plan (Linux's Docker Engine is free).

## Stage 1: Install

1. **Install Homebrew**, the Mac's package installer, if you don't have it (`brew --version` to check). Paste the one-line install command from [brew.sh](https://brew.sh) into Terminal, then run the "Next steps" lines it prints.
2. **Install the tools** Saras needs:

    ```bash
    brew install python@3.12 git ffmpeg node
    ```

    Node.js builds the review page. Check with `python3.12 --version`.
3. **Install Docker Desktop for Mac** from [docker.com](https://www.docker.com/products/docker-desktop/), choosing **Apple Silicon** or **Intel** to match your Mac (Apple menu, About This Mac). Open it and wait until it says it is running.
4. **Apple Silicon only:** in Docker Desktop, Settings, General, turn on **"Use Rosetta for x86_64/amd64 emulation on Apple Silicon"**, then Apply and restart. Attendee runs much faster with it.
5. **Get the code and run setup:**

    ```bash
    git clone https://github.com/<owner>/saras-ai.git
    cd saras-ai
    ./setup.sh
    ```

    Replace `<owner>` with the account the repo lives under: copy the whole address from the green **Code** button on the repo's GitHub page.

    Setup checks the tools, installs Saras, builds Attendee (this is the slow part), builds the review page, and creates your `.env` and `saras.toml`. It is safe to run again; if it says something is MISSING, install that and run it again.

6. **Activate Saras** in this window. Do this every time you open a new Terminal window:

    ```bash
    source .venv/bin/activate
    ```

7. **Tell Saras who you are:**

    ```bash
    saras init --only you
    ```

    Your name, every name people call you in meetings (for example "Ada" and "Ada Lovelace"), your email and your time zone (for example `Asia/Kolkata`).

**Check:** `saras --help` lists the commands, and `saras doctor` shows your details as ok. On an Apple Silicon Mac it also shows a **warn** about emulation: that is expected. Everything else can show FAIL for now.

## Stage 2: First call

Saras joins Meet as a **guest**: it knocks and someone clicks Admit. No Google account is needed yet. (Joining signed in needs a paid Google Workspace account on your own domain, so guest is the normal mode.)

1. **Start Attendee**, the part that joins meetings:

    ```bash
    saras attendee up
    ```

2. **Create an Attendee account and API key.** Open http://localhost:8000 and sign up (the account exists only on your computer). **No email is sent:** Attendee writes the confirmation link to its log. Get it with:

    ```bash
    docker compose -f docker-compose.attendee.yml logs app | grep confirm-email
    ```

    Open the `http://localhost:8000/accounts/confirm-email/...` link it prints, sign in, then Settings, API Keys, create one.
3. **Give the key to Saras:**

    ```bash
    saras init --only attendee
    ```

4. **Make a test meeting** at https://meet.google.com/new and join it yourself, from your phone or another browser.
5. **Run the test call** with your meeting's link:

    ```bash
    saras test-call https://meet.google.com/abc-defg-hij --guest
    ```

6. **Click Admit** when "Saras (your name's AI assistant)" asks to join. Talk for a bit. If macOS asks whether Python may accept incoming network connections, choose **Allow**: the meeting bot in Docker sends Saras the call's audio on port 8765.

**Check:** Saras posts its hello in the meeting chat, the terminal shows who is speaking, you hear a short sound played into the call, and Saras leaves. A 30-second recording of the call is saved, and the terminal says where.

## Stage 3: Your voice

Listening and your cloned voice run on a GPU in your own Modal account, inside its free monthly credit.

1. **Sign up at https://modal.com** on the free Starter plan.
2. **Add a card** (Settings, Usage and billing). This raises the free credit from $5 to $30 a month; nothing is charged while you stay inside it.
3. **Set a workspace spending limit** on the same page, so nothing beyond the free credit can ever be charged.
4. **Create a token** (Settings, API tokens) and give it to Saras:

    ```bash
    saras init --only modal
    ```

5. **Record your voice:** 10 to 30 seconds of you talking normally in a quiet room, saved as WAV or MP3. Then:

    ```bash
    saras init --only voice
    ```

    Give the path of the file itself (dragging it into the window pastes it). The check rejects a sample that is too short, too quiet or distorted. The sample is stored only in your private Modal volume.
6. **Start the speech app and hear your voice:**

    ```bash
    saras warm
    saras voice test "Hi, I am Saras."
    ```

    `saras warm` starts the GPU; the first time it also sets up the speech app in your Modal account, which takes a few minutes.
7. **Try it in a call.** Start your test meeting again, then:

    ```bash
    saras echo-call https://meet.google.com/abc-defg-hij --guest
    ```

    Admit Saras, talk, then say **"Saras, repeat that"**.
8. **Stop the GPU** when done: `saras cool`. (It also stops by itself 5 minutes after the last use.)

No Modal account? `saras attend ... --local` runs speech on your computer with a generic voice (install it with `pip install -e ".[local]"`). It is slower and not your voice.

**Check:** the terminal prints each person's words with their name, Saras repeats your sentence in your voice, and at the end it prints how fast it was. `saras usage` shows this month's GPU spend. If replies take more than about a second, set `gpu = "L4"` under `[speech]` in `saras.toml`.

## Stage 4: Taking part

Gemini decides when Saras speaks and what it says; GitHub and your notes tell it what you've been doing.

1. **Get a Gemini key** at https://aistudio.google.com/apikey.
2. **Turn on billing** for that key's Google Cloud project. The paid tier keeps your meetings out of model training; expect a few cents per meeting.
3. **Set a budget alert** in Google Cloud (Billing, Budgets and alerts), about $5. Then:

    ```bash
    saras init --only gemini
    ```

4. **Create a read-only GitHub token** at https://github.com/settings/personal-access-tokens/new: fine-grained, **only the repos Saras may read**, and Read-only for Contents, Pull requests, Issues and Metadata. Then:

    ```bash
    saras init --only github
    ```

    It asks for the repos too (`owner/name`); add more later with `saras repos add owner/name`.
5. **Write a few notes**, the things GitHub can't see:

    ```bash
    saras note "Finished the login fix; today I am on the API docs"
    saras note --blocker "Waiting on API keys from Priya"
    saras note "If the deploy comes up, say infra is blocking it"
    ```

6. **Prepare and read your update:**

    ```bash
    saras prepare
    ```

    It writes Yesterday / Today / Blockers to `update.md`. Edit the file if you like: Saras says your version. `saras context` shows everything the brain will know.
7. **Run a practice standup** with a friend, or yourself on a second device:

    ```bash
    saras warm
    saras attend https://meet.google.com/abc-defg-hij --guest
    ```

    Saras stays silent while **you** are in the call (it only takes notes). Testing it yourself? Add `--speak-anyway` and it speaks even with you there:

    ```bash
    saras attend https://meet.google.com/abc-defg-hij --guest --speak-anyway
    ```

    Try: "your update?" (using your name), "What about the login fix?", "Is anyone blocked?", "Can you finish this by Friday?", and talking over Saras.

**Check:** Saras introduces itself, gives the update when asked, answers about your work, chimes in about the blocker, **refuses** to promise Friday ("I'll pass that on"), and stops when interrupted. Stop it any time with Ctrl-C, or by saying "Saras, you can leave".

## Stage 5: Email briefings

Briefings come from Saras's own Gmail account, which Stage 6 also uses for its calendar.

1. **Create a free Google account for Saras** at https://accounts.google.com/signup, for example "Saras, Ada's assistant". Google may ask for a phone number.
2. **Turn on 2-Step Verification** for that account at https://myaccount.google.com/security (signed in as Saras, not you).
3. **Create an app password** at https://myaccount.google.com/apppasswords, named "Saras". It is 16 characters.
4. **Give both to Saras:**

    ```bash
    saras init --only gmail
    ```

5. **Run another practice standup** as in Stage 4 and let it end.

**Check:** within about 2 minutes you get an email from Saras's address: **Needs you** first, then the summary, what Saras said, others' action items, and the transcript attached. `saras briefing show <meeting>` prints a briefing and `saras briefing resend <meeting>` sends it again.

## Stage 6: On its own

From here you invite Saras's account to a meeting, and Saras prepares the update an hour before, warms the GPU, joins, takes part, leaves and emails you.

1. **Create a Google Cloud project** at https://console.cloud.google.com (free).
2. **Enable the Google Calendar API** (APIs and services, Library).
3. **Set up the consent screen:** choose *External*, and add **Saras's account as a test user**.
4. **Create an OAuth client** (Credentials, Create credentials, OAuth client ID, type **Desktop app**) and download its JSON file.
5. **Connect Saras's calendar:**

    ```bash
    saras init --only google
    ```

    Give the file's path. A browser opens: sign in as **Saras's** account, not yours, and allow calendar access.
6. **Start Saras on login** so it runs whenever your computer is on. On macOS this is a launchd agent (starts when you log in):

    ```bash
    saras service install
    saras service status
    ```

7. **Invite Saras's Gmail address** to a test meeting at least 70 minutes ahead, like inviting a colleague.
8. **Watch it work:** `saras upcoming` lists the meetings it will attend. The review page at http://localhost:8787 shows them too, with the prepared update, your notes, your voice and live controls.

**Check:** an "update ready" email arrives an hour before, Saras joins on time, and the briefing arrives after. Join that meeting yourself and Saras turns into a silent notetaker.

**Good to know**

- **Admitting Saras:** auto-joined meetings first try to sign in (which needs Google Workspace), then join as a guest. Someone in the meeting admits it. To skip the sign-in attempt, set the meeting to Guest on the review page's Upcoming list.
- **Your computer must be on** at meeting time. Saras keeps it awake from 10 minutes before, and emails you if it missed a meeting because the computer was off. A Mac laptop sleeps when its lid is closed, whatever Saras does: keep the lid open and plugged in at meeting times, or use it closed only with power and an external display.
- **During a meeting** you can pause Saras, stop its notes or make it leave: from the review page, with `saras pause`, `saras stop-notes` or `saras leave`, or by saying it in the call. Anyone in the meeting can ask it to stop recording or leave.
- **One-off meetings** without an invite: `saras schedule <meet-link> <time>`. Skip one: `saras skip <meeting>`.
- **Updating:** `saras update` pulls the latest code and keeps your settings and notes.

## If something goes wrong

Run `saras doctor` first: every problem it finds comes with its fix. The common ones:

| What you see | Fix |
| --- | --- |
| `saras` is not recognised (command not found) | Activate first: `source .venv/bin/activate` |
| setup says Python is MISSING | `brew install python@3.12`, open a new Terminal window, run `./setup.sh` again |
| Docker FAIL | Open Docker Desktop and wait until it is running |
| Calls are choppy or Saras is slow to join (Apple Silicon) | Turn on Docker Desktop's Rosetta setting (Stage 1, step 4); close other heavy apps during meetings |
| Saras joins but there's no sound either way | Allow Python's incoming connections when macOS asks (System Settings, Network, Firewall, Options) |
| A meeting was missed | `saras service status`; keep the lid open and the Mac plugged in at meeting times |
| Attendee FAIL | `saras attendee up`, then check http://localhost:8000 opens |
| Nobody sees Saras knocking | Check Meet's "waiting to join" list; some work meetings block guests entirely |
| Modal FAIL | `saras init --only modal` with a new token from Modal's Settings |
| Gemini FAIL | New key at aistudio.google.com, then `saras init --only gemini` |
| Gmail FAIL | Use the 16-character **app password**, not Saras's normal password |
| Calendar FAIL | `saras calendar connect`, signing in as **Saras's** account; it must be a test user on the consent screen |
| Review page won't open | `saras daemon` isn't running: `saras service install`, or run `saras daemon` |
| Broken after an update | `saras restore ~/.saras/backups/before-update-<date>.zip --force` |

More: [troubleshooting](../troubleshooting.md), [account guides](../accounts.md), [OWNER-SETUP.md](../../OWNER-SETUP.md).
