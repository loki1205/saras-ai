# Handoff: record the Saras demo, unattended

You are Claude Code on the owner's Mac. You can run shell commands and control the owner's Chrome (Claude in
Chrome). The owner is **away**: nobody can answer questions, click permission dialogs or speak. Work from this
document alone and finish with a report.

## Goal

A screen recording **with sound** of one clean run of `saras demo`: a 1-2 minute Google Meet standup where two
pretend teammates (bots "Priya" and "Arjun") ask questions and **Saras** (an AI bot that speaks in the owner's
cloned voice) answers them. Saved on the Mac as `~/Movies/saras-demo-<date>-<time>.mp4` (or `.mkv`), plus the
demo's terminal log next to it.

## How the pieces fit

- **Saras and the bots run in a GitHub Codespace** of the repository `saras-ai` (an Intel Linux machine; the bots do
  not work well on this Mac). You run commands there with `gh codespace ssh -c '<command>'`.
- **The meeting is hosted in the owner's Chrome**, signed in to their Google account. That Chrome tab is the host:
  it must click **Admit** for each bot. Its microphone and camera stay **off** the whole time.
- **The recording is made on the Mac** (screen plus Chrome's sound), see step 4.
- `saras demo <meet-link>` checks everything first, starts a GPU speech server if needed, makes the teammates'
  voices, then starts the bots one at a time. It prints `>>> Admit Saras now`, `>>> Admit Priya now`,
  `>>> Admit Arjun now` when each one is waiting at the door, plays the script, and prints
  `Script finished.` at the end. Then everyone leaves and Saras emails the owner a summary.

## Rules

- Never print, log, paste or report secrets (API keys, tokens, passwords). Pass them only through environment
  variables in commands, as shown below.
- Do not invite anyone, share the meeting link anywhere, or change Google/GitHub settings. Admit only the names
  `Saras (... AI assistant)`, `Priya` and `Arjun`; deny anyone else.
- Use only the Chrome tabs you open. Keep the meeting tab's microphone and camera off.
- Stop the GPU and the Codespace at the end (step 8), even after a failure.
- If something needs a human (a macOS permission dialog, a Google sign-in, a captcha), do not try to get around it:
  stop, clean up (step 8) and report exactly what is needed.

## Steps

### 1. Find and wake the Codespace

```bash
gh codespace list
```

Pick the one for `saras-ai`; call its name `$CS`. Wake it and update it:

```bash
gh codespace ssh -c $CS -- 'cd /workspaces/saras-ai && git pull && saras attendee up'
```

Wait for "Attendee is running". (The first `ssh` after a stop can take a minute.)

### 2. The Gemini key

The Codespace's own Gemini secret may be wrong; the Mac's `.env` has a working key. Read it into a shell variable
without printing it, and pass it into every `saras` command in the Codespace:

```bash
GK=$(grep '^GEMINI_API_KEY=' ~/saras-ai/.env | cut -d= -f2- | tr -d '"\r')
RUN="cd /workspaces/saras-ai && export GEMINI_API_KEY='$GK' &&"
```

### 3. Rehearse (no meeting, about 2-3 minutes)

```bash
gh codespace ssh -c $CS -- "$RUN saras demo --rehearse"
```

It must end with **REHEARSAL PASSED**. If it prints `FIX` lines, do what they say if you can (e.g. `update.md`
missing: write the three lines below into `/workspaces/saras-ai/update.md` in the Codespace), then rehearse again.
If it still fails, go to step 8 and report.

```
Yesterday: <owner first name> finished the login fix and it is now merged.
Today: <owner first name> is working on the API docs.
Blockers: Waiting on API keys from Divya.
```

(Only write `update.md` if it is missing or empty; the owner may have written their own.)

### 4. Get the recorder ready (screen + sound)

Chrome's sound must be in the recording; a silent video is a failed run. Use **OBS** (free):

- If OBS is not installed: `brew install --cask obs`.
- Control it through its built-in WebSocket server (OBS → Tools → WebSocket Server Settings; enable it). Drive it
  from a small Python script (`pip install obsws-python`) or `obs-cmd`, whichever works.
- Scene: a **macOS Screen Capture** source of the main display (or the Chrome window) and an **Application Audio
  Capture** source for Google Chrome (OBS 30+ on macOS 13+). Recording format mp4 or mkv, saved to `~/Movies`.
- **Test before the real thing**: play any sound in Chrome (e.g. a YouTube video), record 10 seconds, and check the
  file has a real audio track: `ffmpeg -i <file> -af volumedetect -f null - 2>&1 | grep mean_volume` must be well
  above -91 dB. Delete the test file.

If macOS blocks screen or audio capture (a permission dialog), stop: the owner must grant **Screen & System Audio
Recording** to OBS in System Settings → Privacy & Security. Report that.

Keep the Mac awake for the whole run: `caffeinate -dims &` (kill it at the end).

### 5. Create the meeting

In Chrome (signed in as the owner): open `https://meet.google.com/new` (or meet.google.com → New meeting → Start an
instant meeting). Join with **microphone off and camera off**. Dismiss pop-ups ("Add others" etc.). Turn on
**captions** (CC button) so the recording has subtitles. Copy the meeting link (`https://meet.google.com/xxx-xxxx-xxx`).
Make the Meet window large and keep it in front; close other panels.

### 6. Record the run

1. Start the OBS recording.
2. Start the demo in the background and keep its output in a log on the Mac:

   ```bash
   LOG=~/Movies/saras-demo-$(date +%Y%m%d-%H%M).log
   gh codespace ssh -c $CS -- "$RUN saras demo <meet-link>" > "$LOG" 2>&1 &
   ```

3. Watch the log (`tail -f` or poll every few seconds). Each time a line says `>>> Admit <name> now`, admit that
   participant in Meet: the "Someone wants to join" pop-up's **Admit**, or the People panel's waiting list
   (**View all** when several are waiting). Admit only the one named, in the order Saras → Priya → Arjun.
   Bots take 30 s to 2 min each to knock.
4. Leave the Meet tab alone while the standup plays (about 1.5 minutes). Do not unmute.
5. When the log shows `Script finished.` and then `Briefing sent` (or the background command exits), wait 5 seconds,
   stop the OBS recording, then leave the call in Chrome (red hang-up button).

### 7. Check the result

- The recording is longer than 60 seconds and its audio is not silent (the volumedetect check above).
- The log has no `demo: Saras did not answer` lines and no tracebacks.

If either check fails, try once more from step 5 with a **new** meeting (at most 3 runs in total). Keep the best
recording; delete the rest.

### 8. Clean up (always)

```bash
gh codespace ssh -c $CS -- "$RUN saras cool"   # stops the GPU
gh codespace stop -c $CS
```

Close the Meet tab if still open, quit OBS, stop `caffeinate`.

## Report

Write `~/Movies/saras-demo-REPORT.md` and end your session with the same text:

- the recording's path and length, and whether the audio check passed;
- how many runs it took and why earlier ones failed (from the logs);
- anything the owner must do (a permission, a sign-in), or "nothing".

No secrets, no meeting links in the report.
