# Handoff: Saras, Story 5 (Email Briefing)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-05-email-briefing.md and build Story 5 on top of Stories 1 to 4. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** within about 2 minutes of Saras leaving a meeting, Loknath gets an email that tells him what needs him, what happened, and what Saras said on his behalf, with the full transcript attached.

**The test that proves it:** after `saras attend` ends, the briefing arrives in Loknath's inbox from Saras's Gmail account, built from that meeting's `MeetingRecord` (Story 3).

This finishes Phase 1: after it, Saras can attend a meeting and report back end to end.

Budget: about 10 hours. Free (Gmail), plus one Gemini request per meeting.

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Input | The meeting's `MeetingRecord` JSON from Story 3: transcript with speakers, Saras's replies and chime-ins with reasons, deferred questions, requests made of Loknath, costs |
| Sections, in order | 1. **Needs you**: deferred questions and anything someone asked Loknath to do, each with who asked and a short quote. 2. **Summary**: about 5 bullets on what was covered and decided. 3. **What Saras said**: the update, each answer, each chime-in with its reason. 4. **Others' action items**, as mentioned. 5. **Footer**: meeting title, date, duration, participants, GPU minutes and estimated GPU and Gemini cost |
| Empty sections | "Needs you" always shows, saying "Nothing needs you" when empty; other empty sections are left out |
| Language | **Always English.** Meetings in Hindi, Tamil, Norwegian or a mix are summarised in English; short quotes keep the original language with an English gloss where the wording matters |
| Written by | Gemini, from the `MeetingRecord`, with a strict format. Facts only from the record; nothing invented |
| Format | Plain, readable HTML with a plain-text alternative. Subject: `Saras: <meeting title> · <n> need you` (or `· nothing needs you`) |
| Transcript | **Attached** as a `.txt` file: one line per utterance with time, speaker and text in the original language, and Saras's own lines marked |
| Sent from / to | From **Saras's Gmail account** (the one created in Story 1) using a **Gmail app password** over SMTP; to Loknath's personal address from config |
| Timing | Sent within about **2 minutes** of Saras leaving |
| Failures | Retried with backoff for up to 30 minutes. The briefing (HTML and transcript) is **always saved locally** as well, so nothing is lost if email fails; `saras briefing resend <meeting>` sends it again |
| Retention | After the briefing is sent, the meeting's transcript, audio and `MeetingRecord` are **deleted** from the laptop and from Modal, unless `keep_meetings` is set in config. The local copy of the briefing itself is kept for 30 days, then deleted |

## 3. Features

- **Briefing builder:** turns a `MeetingRecord` into the sections above with Gemini; validates that every "Needs you" item maps back to a line in the record.
- **Transcript file** writer.
- **HTML and plain-text email** templates.
- **Gmail sender** over SMTP with app-password login, retries and a local outbox.
- **Retention clean-up** after a successful send.
- Commands: `saras briefing show <meeting>` (prints it), `saras briefing resend <meeting>`, and the email sent automatically at the end of `saras attend`.

## 4. Build order

1. Briefing data model and the transcript file.
2. Briefing builder with the scripted fake LLM; the "Needs you" check against the record.
3. HTML and plain-text templates; subject line.
4. Local outbox and the Gmail sender, tested against a **fake SMTP server**.
5. Retries and `saras briefing resend`.
6. Hook into the end of `saras attend`.
7. Retention clean-up.
8. Live test, skipped unless `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` and `BRIEFING_TO` are set: sends a briefing for a recorded `MeetingRecord`.

## 5. Definition of done

- [ ] `pytest` passes with no network, using the fake LLM and fake SMTP server
- [ ] A deferred question and a request made of Loknath both appear under "Needs you" with who asked
- [ ] "Needs you" says "Nothing needs you" when empty, and the subject line matches
- [ ] A Hindi meeting's briefing is in English, with any kept quotes glossed
- [ ] Nothing in the briefing is absent from the `MeetingRecord`
- [ ] The full transcript is attached, in the original language, with Saras's lines marked
- [ ] If sending fails, it retries, the briefing is saved locally, and `resend` works
- [ ] After a successful send, the meeting's transcript, audio and record are deleted unless `keep_meetings` is on
- [ ] The app password is never logged

## 6. Not in this story

- Telegram, Slack or other channels
- Replying to the email to act on items
- Emailing the update for review before the meeting

## 7. Owner setup needed

- On Saras's Google account: turn on 2-step verification, then create an **app password** for mail. Put the address and app password in `.env` as `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`, and your own address as `BRIEFING_TO`.
