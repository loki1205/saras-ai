# The conversation brain (Story 3)

`saras attend <meet-url> [--guest] [--update update.md] [--local] [--speak-anyway]` joins the meeting and takes part. `--speak-anyway` is for testing: Saras speaks even when you are in the call (normally it becomes a silent notetaker).

**Flow.** Meeting audio -> VAD and transcription (Story 2) -> speaker from the Meet captions -> the brain -> speech (Story 2) -> meeting audio out (Story 1). After every finished utterance the LLM (Gemini Flash behind the `LLM` interface) answers with one action:

| Action | When | Result |
| --- | --- | --- |
| `silent` | most of the time | nothing |
| `speak` | addressed by name, an implied question about the work, or it is the owner's turn | up to 3 sentences, third person |
| `chime_in` | the notes or update answer a group question, someone waits on the owner's work, or a note says to raise it | 1 to 2 sentences, at a natural pause, at most 3 per meeting |
| `defer` | outside the owner's work or not answerable | "I'll pass that to <owner>." and the question is logged |

**Rules enforced in code** (whatever the LLM returns): 500 ms wait after an utterance, cancelled if someone else starts speaking; a reply stops within about 200 ms when another participant (not Saras, by caption speaker name) talks over it for 300 ms; sentence limits; chime-in limit, confidence and pause; any reply that agrees to a deadline, task, estimate or decision is replaced with the deferral and logged under `requests`; a per-meeting cost cap (`brain.cost_cap_usd`) after which Saras only defers.

**Files.** `update.md` is the update Saras gives (written by `saras prepare`, see `docs/work-context.md`). The notes store and GitHub activity reach the brain as the *work context*, rebuilt when Saras joins; notes can hold wishes ("if the deploy comes up, say infra is blocking it"). `notes.md` is no longer read.

**Output.** At the end of every meeting a `MeetingRecord` JSON (transcript with speakers, what Saras said and why, deferred questions, requests, interruptions, cost) is written to `~/.saras/meetings/`. Story 5 builds the briefing from it. Every LLM request logs its tokens and estimated cost.

**Pipeline note.** The pipeline is plain asyncio built on Story 1's adapter and Story 2's VAD and speech service, the same way `echo-call` is. Pipecat itself is not used (see the pull request).


## Fast replies

Standups ask the same few things, so Saras answers those without waiting for Gemini or the voice model:

- **Voiced ahead.** As soon as Saras starts standing in, it voices your update from `update.md` (all of it, and the Yesterday, Today and Blockers lines on their own), the deferral ("I'll pass that to ...") and "Let me check.".
- **Recognised from the words.** A line about you (your name, "Saras", or he/his/him while no one else is named) that asks for your update, today, yesterday or blockers plays the matching clip at once. A request ("can he finish this by Friday?") gets the deferral at once and is logged in the briefing.
- **Everything else** about you gets "Let me check." straight away, then the brain's real answer.
- **Transcribed early.** Transcription starts at the first short pause (100 ms), while Saras waits the 400 ms that tell it the turn is over, so the text is usually ready the moment the turn ends.

The clips are your own update word for word, so they cannot promise anything. English only; other languages go the normal way. Turn them off with `quick_answers = false` (and the short acknowledgement with `quick_acknowledge = false`) under `[brain]` in `saras.toml`. Each reply logs a `reply timing` line, and quick ones log `quick answer (...)`.
- **Try it by typing:** `saras chat` runs a pretend standup in the terminal: type lines like `Divya: Saras, what's the update?` and see what Saras would say and how long it took. Only Gemini is used (no meeting, GPU or voice).
- **Changes during the meeting:** a new `update.md` (`saras prepare`, or an edit) or a new note (`saras note`) is picked up within a few seconds, without rejoining. New quick-answer clips are voiced at once.
