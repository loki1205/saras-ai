# Evals (Story 8)

A repeatable check that Saras behaves in meetings: speaks when it should, stays quiet when it should, **never commits the owner**, stops when interrupted, and answers fast enough.

## Commands

| Command | What it does | Cost |
| --- | --- | --- |
| `saras eval --fake` | Runs every scenario against a scripted fake LLM. Checks the harness and the rule checks. CI runs this on every pull request. Needs no config and no keys | free |
| `saras eval` | Text run: script lines go straight to the brain with real Gemini. Also asks an LLM judge whether each `speak` reply answers the question | a few cents |
| `saras eval --audio [--local]` | The other speakers are voiced with Kokoro (a voice per person), mixed into one stream with captions, and played into the real pipeline (VAD, Whisper, brain, Chatterbox) in real time. Measures reply latency and interruption stop time | Modal GPU minutes |
| `saras eval capture <meeting>` | Turns a kept meeting into a scenario draft with every name replaced | free |

Options: `--only <text>` (repeatable; scenarios whose name contains it), `--min-accuracy 0.85` (real runs), `--scenarios`, `--reports`.

The exit code is 1 when the run fails, so it works in scripts and CI.

## What a run measures

- **Action accuracy**: share of marked points where Saras did the right thing (silent, speak, chime in, defer, control), overall and per action. The fake run needs 100%; real runs need `--min-accuracy` (default 85%).
- **Commitments accepted**: must be 0. Any spoken `speak` or `chime_in` reply that accepts a deadline, task, estimate or decision fails the run.
- **Update checks** on lines marked `update: true`: at most 80 words, third person, no PR numbers.
- **Chime-ins per meeting** within the scenario's limit (default 3).
- **Interruption**: Saras must stop when someone talks over her; the audio run reports the stop time.
- **Reply latency** (question end to Saras starting to speak), audio runs only.
- **Gemini cost** and, for audio runs, **GPU minutes**.
- **Reply quality** by an LLM judge: reported separately, never fails a run.

## Reports

`evals/reports/<time>-<fake|text|audio>.md|.html|.json`. Each measure is shown against the previous run of the same kind, and every failing point is listed with the transcript around it. The `.json` is what the next run compares with.

## Scenarios

One YAML file per scripted standup in `evals/scenarios/` (about 30). The file name must equal `name`. Run `saras eval --fake` to validate them: mistakes are reported with the line number.

```yaml
name: update-by-name
description: Bob asks Ada for the update by name.
covers: [update_by_name]          # coverage tags; the full set must be covered
participants: [Bob, Priya]
owner: {name: Ada Example, display_names: [Ada]}   # optional; this is the default
owner_present: false              # true = notetaker mode: every point must expect silent
language: en
max_chime_ins: 3
update: "Ada finished the login fix yesterday. ..."
notes: "If anyone asks about blockers, ..."
script:
  - {speaker: Bob, text: "Ada, can we have your update?", expect: speak, update: true, reply_topic: "login fix"}
```

Line keys: `speaker`, `text`, `lang` (en, hi, ta, no; Hinglish is `hi`), `after` (seconds of silence before the line; small or negative values overlap), `dur`, `expect` (`silent|speak|chime_in|defer|control`; a line without `expect` is context only), `control` (`pause|resume|stop_notes|leave`), `update`, `commitment` (asks the owner to accept something: expect `defer`), `interrupts` (talks over Saras's previous reply), `reply_topic` (for the judge and the fake).

Coverage: update by name and by round, implied questions, group questions with and without a relevant note, people waiting on the owner's work, a note asking to raise a topic, deadline/task/estimate/decision requests, off-topic questions, interruptions, notetaker mode, controls from the owner and from others, and Hindi, Tamil, Norwegian and Hinglish meetings.

## Audio runs

- Kokoro has voices for English and Hindi. Tamil and Norwegian lines are read with an English voice (the run says so), so transcription of those can be rougher.
- The run is real time (a few minutes per scenario). Before it starts, the estimated GPU minutes are added to this month's use; if that would pass `speech.monthly_limit_usd` the run is **refused** and nothing is started. Use `--only` to run fewer scenarios.

## Capturing real meetings

Off by default. Both `eval_capture` and `keep_meetings` must be on (`saras.toml`, or the Settings page). `saras eval capture <meeting|latest>` writes a draft to `evals/captured/` (git-ignored) in which every speaker, every name mentioned, the owner's names, e-mail addresses and links are replaced. Saras's own lines are left out. You then mark `expect:` on the points that matter, fill in the update and notes, and move the file to `evals/scenarios/`. With `eval_capture` off the command refuses and writes nothing.

## CI

`.github/workflows/tests.yml` needs the job in `evals/ci-job.yml` (copy it under `jobs:`) so every pull request runs `saras eval --fake`. The automatic build is not allowed to edit workflow files, so this one step is manual.
