# Speech on Modal

Saras turns meeting audio into text (faster-whisper large-v3-turbo, language detected per utterance) and text into speech in your cloned voice (Chatterbox Turbo). Both models run in **one** Modal GPU container (`saras-speech`, a T4 by default) that is on only while Saras is in a meeting.

> **Status.** The Modal app (`src/saras/speech/modal_app.py`), `saras warm/cool`, and the voice upload follow Modal's and Chatterbox's published APIs but have **not been run on real Modal** by the automated build (no account or GPU). The first person to run them should fix anything that differs and record it here. The protocol, budget guard, VAD, speaker matching and client are tested against fakes.

## Setup (once)

1. Modal account on the free Starter plan; add a card to unlock the $30 monthly credit, then **set a workspace spending limit** (Modal dashboard, Settings, Usage) so nothing beyond the credit can be charged.
2. `pip install -e ".[modal]"` then `modal token new`. Put `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET` in `.env`.
3. Put a long random string in `.env` as `SARAS_SPEECH_SECRET` (for example `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Saras and the Modal app share it.
4. Record 10 to 30 seconds of yourself talking normally (no noise or music), then `saras voice set my-voice.wav`. It is checked (length, loudness, clipping), converted and uploaded to the private Modal volume `saras-voice`. It never enters the repo or the logs. Set the voice **before** `saras warm`: a running container does not see a newer sample.
5. `saras voice test "Hello, this is my assistant"` plays the cloned voice.

## Every meeting

```bash
saras warm        # ~3 minutes before; deploys (a no-op if unchanged) and starts the GPU
saras echo-call https://meet.google.com/abc-defg-hij
saras cool        # optional: stop at once. Otherwise it scales to zero 5 minutes after the last request
saras usage       # this month's estimated spend
```

`saras warm` refuses once the month's estimate reaches `monthly_limit_usd` (default $25). The estimate comes from `~/.saras/gpu-usage.jsonl` (session starts, activity and ends) times `gpu_hourly_usd`. It is not Modal's bill; keep the Modal spending limit as the real guard.

## Laptop mode

`saras echo-call <url> --local` and `saras voice test "..." --local` need no Modal account and no GPU: faster-whisper small on CPU and Kokoro's generic voice. Install with `pip install -e ".[local]"`. Slower, and not your voice.

## Latency

`saras echo-call` prints, when the call ends, the median and worst of: utterance cut → transcript, and reply text → first audio. ("Speech end → transcript" starts when the VAD cuts the utterance, which is 400 ms after the speaker stopped.) If replies take more than about 1 second on the T4, set `gpu = "L4"` in `saras.toml` and run `saras warm` again.

## Live tests

`pytest -m live tests/test_speech_live.py` needs `MODAL_TOKEN_ID`, `SARAS_SPEECH_SECRET`, `SARAS_TEST_VOICE`, `SARAS_TEST_MEET_URL`, a warm GPU, and `SARAS_TEST_CLIPS` (a folder with `en.wav`, `hi.wav`, `ta.wav`, `no.wav`). They are skipped otherwise.


## Accents and languages

Whisper guesses the language of every line. On short lines in accented English (Indian English, for one) it can
guess Portuguese or Japanese and then write nonsense. List the languages your meetings use under `[speech]`:

```toml
languages = ["en", "hi"]
```

One language: Whisper never guesses. Several: its guess is kept only if it is one of them, otherwise the likeliest
listed one is used; lines shorter than a second use the first. Saras also tells Whisper the names of everyone in
the call, so names come out right more often. For more accuracy with accents set `whisper_model = "large-v3"`
(a little slower; `saras warm` rebuilds the speech app once). Meet's own captions are only used for who said what.

To see exactly what Whisper heard (to compare with Meet's captions), start Saras with `SARAS_LOG_TEXT=1`, e.g.
`SARAS_LOG_TEXT=1 saras demo <link>`. Off by default, so logs never hold what people said.

For the best accuracy with accents: `languages = ["en"]`, `whisper_model = "large-v3"`, `whisper_beam = 5`
(about half a second slower per line). After changing these run `saras cool`, then `saras warm`.
