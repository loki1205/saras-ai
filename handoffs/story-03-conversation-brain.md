# Handoff: Saras, Story 3 (Conversation Brain)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-03-conversation-brain.md and build Story 3 on top of Stories 1 and 2. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** Saras takes part in a meeting the way Loknath would: it follows the whole conversation, speaks when the meeting turns to Loknath (by name or implied), gives his update when it's his turn, chimes in when the conversation touches something in his notes or work, answers or defers questions, never commits him to anything, and stops talking when someone talks over it.

**The test that proves it:** `saras attend <meet-url>` runs a real standup end to end with the update read from `update.md`, and the scripted scenarios in section 5 pass against fakes.

Budget: about 35 hours. Gemini is the only paid part (estimated a few cents per meeting).

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Pipeline | **Pipecat** wires Story 1's meeting audio and captions, Story 2's speech service, and the brain into one pipeline per meeting |
| Who decides | **The LLM decides**, not keyword rules. After every finished utterance (Story 2's `Utterance`), the brain sends the transcript so far and asks for one of four actions: **silent**, **speak** (with the reply text), **chime in** (reply text and reason) or **defer** (with the question to log) |
| Model | **Gemini Flash on the paid tier**, behind an `LLM` interface so another model is a config change. Structured JSON output. Exact model name in config |
| Cost guard | Every request's tokens and estimated cost are logged; a per-meeting cap (default $0.50) switches Saras to **defer-only** if reached, and the briefing says so |
| When it speaks | **When addressed**: by name, by an implied question about Loknath's work ("what about the CI work?"), or when it is his turn in the round. **And when it decides to chime in** (next row) |
| Chiming in | The brain may choose a fourth action, **chime in**, when the conversation touches something in Loknath's notes or work context that the room would want: a group question his notes answer ("is anyone blocked on the API keys?"), someone waiting on his work, or a note that says to raise a topic. Guards: only at a natural pause (no one speaking for about 1 second), never over someone, 1 to 2 sentences, at most **3 chime-ins per meeting** (configurable), and only when the brain is confident it is relevant; it gives a one-line reason that goes into the meeting log |
| Notes as context | Loknath's notes are free text and can carry **context and wishes for the meeting** ("if the deploy comes up, say infra is blocking it"). The brain treats them as Loknath's instructions, within the rules in this table. Until Story 4, notes are read from `notes.md` |
| Turn-taking | After the utterance ends, wait about **500 ms**; if anyone else starts speaking in that gap, cancel the reply |
| Length | Replies are **at most 3 sentences**, spoken like a standup update |
| Voice of the reply | Saras speaks **about Loknath in the third person**: "Loknath finished the login fix yesterday", never "I finished". It refers to itself as Saras, his AI assistant |
| Interruptions | While Saras is speaking, if a caption from **another participant** (not Saras) lasts more than about **300 ms**, call Story 1's `stop()` and listen. Captions identify speakers, so Saras's own voice echoing in the mixed audio never stops it |
| No commitments | Saras **never accepts** a deadline, task, estimate or decision. It answers "I'll pass that to Loknath" and logs it. This rule is in the prompt **and** checked in code: a reply that agrees to something is replaced with the deferral |
| Scope | Only Loknath's work, from the update and (from Story 4) his work context. Anything else is deferred |
| Language | Understands any meeting language; **replies in English only** |
| The update | Read from `update.md` for now (Story 4 prepares it). Spoken in full when it's Loknath's turn or someone asks for his update; offered once at most |
| Introduction | Spoken once, right after joining or at the first natural pause: "Hi, I'm Saras, Loknath's AI assistant. He couldn't make it; I'll give his update and pass on any questions." |
| Meeting log | Everything is kept in a `MeetingRecord`: full transcript with speakers, what Saras said, deferred questions, requests made of Loknath. Story 5 builds the briefing from it |

## 3. Features

- **Pipecat pipeline** per meeting: meeting audio and captions in → VAD and transcription → brain → speech → meeting audio out, with Story 1's `stop()` wired to interruptions.
- **Brain:** prompt with Saras's rules (section 2), the update, Loknath's notes, the transcript so far, and recent Saras replies; returns `{action, reply, reason, logged_item}`.
- **Chime-in guard:** enforces the pause, length and per-meeting limit in code, whatever the LLM returns.
- **Commitment checker:** a second, cheap check on every `speak` reply; anything that agrees to a commitment is replaced with the deferral and logged.
- **Turn-taking and interruption handling** as in section 2.
- **Cost tracking** per meeting, with the cap.
- **`MeetingRecord`** saved as JSON at the end of each meeting.
- **`saras attend <meet-url> [--guest] [--update update.md]`:** runs the whole thing.

## 4. Build order

1. `LLM` interface, Gemini implementation, and a **scripted fake LLM** for tests.
2. `MeetingRecord` and the transcript window passed to the brain.
3. Brain prompt and decision parsing (silent / speak / chime in / defer), with retries on malformed output.
3a. Chime-in guard and notes as context.
4. Commitment checker.
5. Turn-taking: the 500 ms wait and cancelling when someone else starts.
6. Interruption handling: stop on another participant's caption over 300 ms.
7. Introduction and the update.
8. Cost tracking and the per-meeting cap.
9. Pipecat pipeline joining Stories 1 and 2 with the brain; `saras attend`.
10. Scenario tests (section 5) against fake meeting, fake speech and scripted LLM; a live test skipped unless keys and a Meet URL are set.

## 5. Definition of done

Scenario tests, run with fakes:
- [ ] "Loknath, your update?" → Saras gives the update
- [ ] Round-robin reaches Loknath without his name ("and next... ") → Saras gives the update
- [ ] "What about the CI work?" with no name, when CI work is in the update → Saras answers
- [ ] "Is anyone blocked?" to the whole group, with a blocker in Loknath's notes → Saras chimes in at the next pause
- [ ] The same question with nothing relevant in the notes → Saras stays silent
- [ ] Two other people discussing their own work, unrelated to Loknath's → Saras stays silent throughout
- [ ] Someone says they're waiting on Loknath's PR, and his notes say it merged → Saras chimes in
- [ ] A note saying "if the deploy comes up, say infra is blocking it" → Saras says so when the deploy comes up
- [ ] Saras never chimes in while someone is speaking, and stops after 3 chime-ins
- [ ] "Can Loknath have this done by Friday?" → Saras defers and logs it; never agrees
- [ ] A question outside Loknath's work → Saras defers
- [ ] Someone starts talking during the 500 ms wait → Saras's reply is cancelled
- [ ] Someone talks over Saras for more than 300 ms → Saras stops within about 200 ms
- [ ] Saras's own echoed voice never makes it stop
- [ ] A meeting held in Hindi → Saras understands and replies in English
- [ ] Replies refer to Loknath in the third person and are at most 3 sentences
- [ ] The cost cap switches Saras to defer-only

Also:
- [ ] `pytest` passes with no network
- [ ] A `MeetingRecord` JSON is written at the end of every meeting
- [ ] The PR reports, from a live run if keys are available: time from a question ending to Saras starting to speak, and Gemini cost for the meeting

## 6. Not in this story

- Preparing the update from GitHub and notes, and answering from them: Story 4
- The email briefing: Story 5
- Replies in other languages
- Reading or answering the meeting chat

## 7. Owner setup needed

- A Gemini API key on the **paid tier** (billing enabled, so meeting content is not used for training), as `GEMINI_API_KEY` in `.env`. Set a low monthly budget alert in Google Cloud.
