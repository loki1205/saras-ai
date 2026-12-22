# Handoff: Saras, Story 2 (Speech on Modal)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-02-speech-on-modal.md and build Story 2 on top of Story 1. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** Saras can turn the meeting's audio into text with speaker names, and turn text into speech in Loknath's cloned voice, fast enough for a live conversation. Both models run on one Modal GPU that is on only while Saras is in a meeting.

**The test that proves it:** `saras echo-call <meet-url>` joins a call; whenever someone finishes speaking, it prints `Speaker: words`; when someone says "Saras, repeat that", it repeats the previous sentence back into the call in Loknath's voice. (A throwaway test command: the real decision-making is Story 3.)

Budget: about 25 hours. **Must stay free** (see section 2, Cost).

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Cost | **Zero spend.** Everything runs on open-source models and Modal's monthly free credit ($30 with a card added). Saras must never be the reason Modal charges money: see "Budget guard" below, and the owner sets a Modal workspace spending limit |
| One GPU, both models | One Modal app, `saras-speech`, with **one GPU container serving both** Whisper and Chatterbox, so a meeting uses one GPU, not two |
| GPU | **T4** by default, set in one config value. Story 2 measures latency on a T4; if replies are slower than about 1 second, the PR says so and recommends L4 (still within free credit for a daily standup, fewer hours) |
| On and off | `saras warm` starts the container (about 3 minutes before a meeting; Story 6 will call it automatically). It stays up while Saras is in a call and **scales to zero 5 minutes after the last request**, or at once on `saras cool`. No container ever stays up between meetings |
| Budget guard | Saras records every GPU session's start and end in a local file and estimates the month's spend. `saras warm` **refuses to start** once the month's estimate reaches $25 (configurable), and `saras usage` shows the month so far |
| Speech-to-text | **faster-whisper, large-v3-turbo**, language **detected automatically** per utterance. Meetings may be English, Hindi, Tamil, Norwegian or a mix; transcripts stay in the **original language** (no translation) |
| How audio is cut | **Silero VAD on the laptop side** splits the mixed stream into utterances (end of utterance after about 400 ms of silence). Each utterance goes to Whisper; partial results are not needed |
| Who said it | Each transcribed utterance gets the speaker from Story 1's Meet captions with the **largest time overlap**; no overlap → "Unknown". The result is `Utterance(speaker, text, language, start, end)` |
| Text-to-speech | **Chatterbox Turbo** (MIT licence), cloned zero-shot from Loknath's recorded sample. **English replies only** in v1 |
| Streaming speech | Text is split into sentences; the first sentence's audio is sent as soon as it is ready, so playback starts before the whole reply is made. Output is resampled to 16 kHz mono for Story 1's `speak()` |
| Voice sample | A recording Loknath supplies (about 10 to 30 seconds, clean, WAV or MP3). `saras voice set <file>` checks it (length, loudness, no clipping), converts it, and uploads it to a **private Modal volume**. It never goes into the repo or the logs |
| Laptop mode | `--local` runs speech on the laptop without Modal: **faster-whisper small** on CPU and **Kokoro** (a generic voice) for speech. For development only; slower and not your voice |
| Connection | Saras talks to the Modal app over one websocket per meeting (audio utterances in, transcripts out; text in, audio out), authenticated with a shared secret |

## 3. Features

- **Modal app `saras-speech`:** container image with faster-whisper, Chatterbox Turbo and their weights baked in (so starts don't download them); both models loaded once per container; websocket endpoint; secret check; idle scale-down after 5 minutes.
- **Speech client in Saras:** `SpeechService` interface with `transcribe(utterance_audio) -> text, language` and `speak(text) -> async stream of PCM`, implemented twice: Modal and local.
- **VAD segmenter:** Silero VAD over Story 1's mixed audio frames, emitting utterances with start and end times.
- **Speaker matching:** joins utterances with captions by time overlap.
- **Voice commands:** `saras voice set <file>`, `saras voice test "<text>"` (plays your cloned voice locally to check it).
- **GPU commands:** `saras warm`, `saras cool`, `saras usage`.
- **Latency measurement:** each utterance logs speech-end → transcript time; each reply logs text → first audio time. `saras echo-call` prints a summary at the end (median and worst).
- **`saras echo-call <meet-url>`:** the end-to-end check in section 1.

## 4. Build order

1. `SpeechService` interface, data types, and a **fake speech service** for tests (returns canned text and a tone), so everything else tests without a GPU.
2. VAD segmenter, tested on recorded audio with known pauses.
3. Speaker matching with captions, tested on hand-made timelines (overlaps, gaps, two people talking at once).
4. Local implementation: faster-whisper small and Kokoro.
5. Budget guard and usage file.
6. Modal app: image, both models, websocket, secret, scale-down.
7. Modal client implementation, `saras warm` / `cool` / `usage`.
8. Voice sample command and upload to the private volume.
9. `saras echo-call` and latency summary.
10. Live tests (skipped unless `MODAL_TOKEN_ID`, a voice sample, and `SARAS_TEST_MEET_URL` are set): transcribe a recorded clip in each of English, Hindi, Tamil and Norwegian; measure latency on the T4.

## 5. Definition of done

- [ ] `pytest` passes with no network and no GPU, using the fake speech service
- [ ] Utterances come out with the right speaker on the hand-made caption timelines
- [ ] Language is detected per utterance; the four test clips are transcribed in their own language (live test)
- [ ] `saras voice set` rejects a sample that is too short, too quiet or clipped, and stores a good one only in the private Modal volume
- [ ] Speech in the cloned voice starts playing before the whole reply has been generated
- [ ] The container scales to zero 5 minutes after the last request, and `saras cool` stops it at once
- [ ] `saras warm` refuses once the month's estimate reaches the limit
- [ ] The PR reports measured latency on a T4: speech end → transcript, and text → first audio (median and worst), with an L4 recommendation if over about 1 second
- [ ] `--local` works on a laptop with no GPU and no Modal account
- [ ] No secret, voice sample or meeting audio is committed or logged

## 6. Not in this story

- Deciding when Saras should speak, what to say, and stopping when interrupted: Story 3 (Story 1 already provides `stop()`)
- Replies in languages other than English
- Translating transcripts
- Starting the GPU automatically before calendar meetings: Story 6
- The review page where the voice sample can be recorded in the browser: Story 7

## 7. Owner setup needed

- A Modal account on the free Starter plan. Add a card to unlock the full $30 monthly credit, then **set a workspace spending limit** so nothing beyond the credit can ever be charged.
- `modal token new` on the laptop, and the token as `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` in `.env`.
- Your voice recording: about 10 to 30 seconds of you talking normally, no background noise or music.
