# Demo: a scripted standup

`saras demo` runs a 1-2 minute standup for showing Saras off. Two pretend teammates (Priya and Arjun) join the
call as extra bots and say their lines; Saras joins as usual and answers for real: instant answers from
`update.md`, Gemini for the rest, your cloned voice. You are in the call too and say one line.

Run it in a GitHub Codespace ([docs/codespaces.md](codespaces.md)). On an Apple Silicon Mac the bots are slow and
drop audio, because Attendee's Chrome is built for Intel and has to be translated.

## The runbook

```bash
git pull
saras attendee up              # after the Codespace (re)starts; quick when already running
saras demo --rehearse          # 2 minutes: the whole script in a simulated meeting, with the real Gemini
```

The rehearsal checks your settings, update and Gemini key, then plays the script against Saras in a simulated
call that has the real call's timing problems (late captions, a drifting audio clock, Saras's own voice coming
back). It must end with **REHEARSAL PASSED**. If it lists something to fix, fix that first.

Then, for real:

1. Create a meeting at meet.google.com/new, join it, and start recording your screen.
2. In the Codespace:

   ```bash
   saras demo https://meet.google.com/abc-defg-hij
   ```

   It checks everything again and starts the GPU itself if it is not running (1-3 minutes).
3. Admit **Saras**, then **Priya**, then **Arjun**, one at a time, when the terminal says `>>> Admit ... now`.
4. Near the end, when the terminal shows **YOUR LINE**, say it.
5. At the end everyone leaves and Saras emails the briefing.

## What the script asks, and what Saras answers

| Line | Saras |
|---|---|
| Arjun, after his own update: "Saras, over to you." | your whole update, instantly |
| Arjun: "Is anything blocking (you)?" | your Blockers line, instantly |
| Priya: "What is (you) working on today?" | your Today line, instantly |
| Priya: "Can (you) finish the API docs by Friday?" | "I'll pass that to (you)" (never promises) |
| Arjun: "How did the login fix go?" | "Let me check.", then Gemini's answer from your update |
| You: "Thanks Saras, that's all from me." | (Priya wraps up) |

## update.md

Three lines, with these labels:

```
Yesterday: Ada finished the login fix and it is now merged.
Today: Ada is working on the API docs.
Blockers: Waiting on API keys from Divya.
```

Saras picks up changes to `update.md` (and `saras note`) during the meeting.

## Changing the script

Copy `demo/standup.toml`, edit the lines, and pass `--script my-demo.toml` (to the rehearsal too). `{owner}` becomes
your name; `wait_for_saras = true` makes the next line wait until Saras has answered; `who = "you"` lines are yours.
