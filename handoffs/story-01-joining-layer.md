# Handoff: Saras, Story 1 (Joining Layer)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-01-joining-layer.md and build Story 1. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** Saras can join a Google Meet call, hear it, know who is speaking, and speak into it. There is no brain, no speech recognition and no voice yet: those are Stories 2 and 3. This story is the pipe everything else plugs into.

**The test that proves it:** `saras test-call <meet-url>` joins a real call, prints who speaks as captions arrive, records 30 seconds of the meeting to a WAV file, plays a short WAV back into the call, and leaves.

This is the first story, so it also creates the Python project.

Budget: about 25 hours. Zero cost.

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Language and layout | Python 3.12, package `saras` under `src/`, `pyproject.toml`, `pytest`, a `saras` command-line entry point. Async throughout (`asyncio`) |
| Meeting bots | **Attendee**, open source, self-hosted with Docker Compose (Attendee, Postgres, Redis). Pin an exact Attendee version. Saras calls Attendee's REST API and runs its own websocket server that Attendee connects to for realtime audio |
| Platform | **Google Meet only** in this story. Put the platform behind a `MeetingAdapter` interface so Zoom and Teams can be added later without touching the rest |
| Join modes | **Two modes, chosen per meeting.** *Signed in*: joins with Saras's own Google account, so no one has to admit it. *Guest*: joins by name and waits until someone clicks Admit. Default is signed in. **If a signed-in join is refused or blocked (for example a work meeting that bars outside accounts), fall back to guest automatically** and log why |
| Owner settings | This story creates the **owner settings** every later story reads: name, display names in meetings, email, time zone. Nothing about any particular person is hard-coded; Loknath is just the first owner (see `handoffs/README.md`) |
| Display name | `Saras (<owner name>'s AI assistant)`, from the owner settings |
| Audio in | Attendee's realtime websocket sends one **mixed** stream (`realtime_audio.mixed`): 16 kHz, mono, 16-bit PCM, base64. Saras exposes it as an async stream of timestamped frames |
| Who said what | Attendee's live **Meet captions** carry speaker names. Saras turns them into timestamped `Caption(speaker, text, start, end)` events. Captions are used for **names and timing**; accurate words come from Whisper in Story 2, aligned to these timestamps |
| Languages | Meetings may be in English, Hindi, Tamil, Norwegian or a mix. Caption language is a per-meeting setting (default English); wrong-language caption text is acceptable because only the speaker names and timing are relied on. Saras will **reply in English only** in v1 (later stories) |
| Audio out | Saras sends `realtime_audio.bot_output` chunks (16-bit PCM, 16 kHz) **paced at real time**, about 100 ms per chunk with at most 200 ms queued ahead. Attendee has no documented way to cancel queued audio, so **stopping means no longer sending**. `speak()` returns a handle whose `stop()` silences Saras within about 200 ms |
| Saying it's an AI | On joining, Saras posts a chat message: "Hi, I'm Saras, <owner name>'s AI assistant. I'm taking notes for them and may answer questions about their work." The spoken introduction comes with the voice in a later story |
| Leaving | Saras leaves when the meeting ends, when it is the only participant left, on `saras leave`, or after a maximum of 90 minutes (configurable) |
| Secrets | Attendee API key and any credentials in `.env` (git-ignored), read through one settings module. Never logged |
| Not your own machine's audio | Nothing in this story uses the laptop's microphone or speakers; all audio goes through Attendee |

## 3. Features

- **Attendee setup:** `docker-compose.attendee.yml` plus a short `docs/attendee.md` covering first start, creating the Attendee API key, and logging Saras's Google account into Attendee for signed-in joins (check Attendee's docs for the current way to do this, for example its Google login groups, and record exactly what worked).
- **`MeetingAdapter` interface** with `join(url, mode)`, `leave()`, `audio_frames()`, `captions()`, `participants()`, `speak(pcm_stream)`, `send_chat(text)`, and status events (waiting to be admitted, joined, admitted, ended, failed with reason).
- **Google Meet adapter** built on Attendee: creates the bot, follows its state through Attendee's webhooks or by polling, handles both join modes and the automatic fallback.
- **Realtime audio server:** a websocket endpoint Attendee connects to; decodes incoming mixed audio into frames; encodes and paces outgoing audio; copes with Attendee reconnecting.
- **Captions:** parsed into `Caption` events with speaker name and timestamps; participant joins and leaves tracked.
- **Command line:**
  - `saras attendee up` / `down`: start or stop the local Attendee stack
  - `saras join <meet-url> [--guest]`: join and stream captions to the terminal
  - `saras say <wav>`: play a WAV into the current call (resampled to 16 kHz mono)
  - `saras leave`
  - `saras test-call <meet-url> [--guest]`: the end-to-end check described in section 1
- **Logs:** one line per state change and per caption, with the meeting and bot id.

## 4. Build order

1. Project skeleton: `pyproject.toml`, package, settings from `.env` and a config file with the owner settings, CLI entry point, pytest running in CI.
2. A **fake Attendee** for tests: a small local server that mimics the REST endpoints and the realtime websocket (sends recorded mixed audio and captions, accepts bot output). Everything below is tested against it.
3. `MeetingAdapter` interface and data types (`AudioFrame`, `Caption`, `Participant`, status events).
4. Realtime audio server: incoming frames, outgoing paced audio, `stop()`.
5. Google Meet adapter: create bot, follow state, both join modes, fallback.
6. Captions and participants.
7. Chat announcement on join, leaving rules.
8. CLI commands, then `saras test-call`.
9. Attendee Docker Compose file and `docs/attendee.md`.
10. A live test against a real Meet call, skipped unless `ATTENDEE_API_KEY` and `SARAS_TEST_MEET_URL` are set.

## 5. Definition of done

- [ ] `pytest` passes with no network, using the fake Attendee
- [ ] Join in signed-in mode reaches "joined" without anyone admitting the bot (fake Attendee test, and live test when configured)
- [ ] Join in guest mode reports "waiting to be admitted", then "joined" once admitted
- [ ] A refused signed-in join falls back to guest automatically, and the log says why
- [ ] Mixed audio arrives as 16 kHz mono frames with timestamps; `saras test-call` writes a playable 30-second WAV
- [ ] Captions arrive as events with speaker names and timestamps
- [ ] `saras say` plays audio into the call at normal speed, without gaps
- [ ] `stop()` silences outgoing audio within about 200 ms (tested with the fake Attendee)
- [ ] The chat announcement is posted on joining
- [ ] Saras leaves when the meeting ends, when it is alone, on `saras leave`, and at the time limit
- [ ] No secret appears in logs or in the repository
- [ ] `docs/attendee.md` lets the owner start Attendee and sign in Saras's account from scratch

## 6. Not in this story

- Speech recognition (Whisper) and aligning words to speakers: Story 2
- Any voice or text-to-speech: Story 2
- Deciding when to speak, answering, interruptions as behaviour: Story 3
- Zoom and Teams adapters
- Calendar and automatic joining: Story 6
- Install and setup for any user: Story 9

## 7. Owner setup needed

- Create a free Google account for Saras, for example "Saras, Loknath's assistant". Google may ask for a phone number.
- Docker Desktop on the laptop.
- For the live test: a Meet link you control, and the account invited to it.
- For work meetings: if the organisation blocks outside accounts, Saras falls back to guest and a colleague admits it.
