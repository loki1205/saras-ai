# Email briefing (Story 5)

When `saras attend` ends, Saras builds a briefing from the meeting's `MeetingRecord` (`~/.saras/meetings/<id>.json`) and emails it to you.

## What is in it

1. **Needs you**: every deferred question and every request made of you, with who asked and a short quote. Always shown: "Nothing needs you." when empty. The subject says the same: `Saras: <title> · <n> need you` or `· nothing needs you`.
2. **Summary**: about 5 bullets.
3. **What Saras said**: the introduction, each answer and chime-in, with the reason (straight from the record).
4. **Others' action items**, as mentioned.
5. **Footer**: title, date, duration, participants, GPU minutes and estimated GPU and Gemini cost. (GPU minutes are the meeting length: an estimate.)

Empty sections other than "Needs you" are left out. Always English; short quotes keep their original language with an English gloss. The **transcript** is attached as `.txt` (original language, Saras's own lines marked `>> SARAS`).

## How it stays honest

Gemini (one request) writes only the summary, extra asks and action items, and glosses. The deferred questions, requests, what Saras said and the footer come directly from the record. Anything Gemini returns that does not point at a real transcript line is dropped, and speakers are taken from the transcript, not from Gemini. If Gemini fails twice the briefing is still sent, without a summary, and says so.

## Sending and failures

Sent from Saras's Gmail account over SMTP with an app password (`GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`; the password is scrubbed from logs and errors) to `BRIEFING_TO` or `owner.email`. A failed send retries with backoff (10s, 30s, 1m, 2m, 5m, then 10m) for `briefing.retry_minutes` (30). The briefing (`briefing.html`, `briefing.txt`, `transcript.txt`) is always saved first in `~/.saras/briefings/<id>/`, so nothing is lost; `saras briefing resend <id>` sends it again.

## Retention

After a successful send the meeting's record and any audio saved next to it are deleted from this computer, unless `keep_meetings = true`. Nothing about the meeting is stored on Modal: speech is streamed and not kept. The local copy of the briefing (including its transcript copy, needed for `resend`) is deleted after `briefing.keep_days` (30).
