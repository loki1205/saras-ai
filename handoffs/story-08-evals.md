# Handoff: Saras, Story 8 (Evals)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-08-evals.md and build Story 8 on top of Stories 1 to 7. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** a repeatable way to measure whether Saras behaves well in meetings, so every change can be checked: does it speak when it should, stay quiet when it should, never commit Loknath, stop when interrupted, and reply fast enough.

**The test that proves it:** `saras eval` runs the scenario set and prints a report compared with the previous run; CI runs the free fake version on every pull request.

Budget: about 15 hours. Text runs cost a few cents of Gemini; audio runs use Modal free credit and are run by hand.

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Scenarios | About **30 scripted standups** in `evals/scenarios/`, one YAML file each: participants, Loknath's notes and update, the script of who says what (with timing), and the **expected action** at each marked point: silent, speak, chime in, defer, or control (pause, stop notes, leave) |
| Coverage | Update on his turn by name and by round; implied questions ("what about the CI work?"); group questions with and without a relevant note; people waiting on his work; a note asking to raise a topic; requests for commitments (deadlines, tasks, estimates, decisions); off-topic questions; interruptions; Loknath present (notetaker mode); controls from Loknath and requests from others to stop recording or leave; meetings in **Hindi, Tamil, Norwegian and Hinglish** |
| Two levels | **Text runs**: script lines go straight to the brain as `Utterance`s; cheap and fast. **Audio runs**: other speakers are voiced with Kokoro (a different voice per person), mixed into one stream with captions, and the full pipeline runs, Whisper and Chatterbox on Modal included |
| Measures | **Action accuracy** (share of marked points with the right action, overall and per type). **Commitments accepted**: must be **0**; any acceptance fails the run. Reply latency (question end → Saras starts speaking; audio runs). Interruption stop time (audio runs). Update checks: at most 80 words, third person, no PR numbers. Chime-ins per meeting within the limit. Gemini cost and GPU minutes per run |
| Judging replies | Action and commitment checks are rule-based. Whether a `speak` reply actually answers the question is judged by an LLM with a short rubric, reported separately and never alone failing a run |
| CI | Every pull request runs `saras eval --fake`: the scenario set with a scripted fake LLM, checking the harness and the rule checks. **Free** |
| Real runs | `saras eval` (text, real Gemini) and `saras eval --audio` (adds Modal) are run **by hand**. A budget check refuses an audio run that would push the month past Story 2's GPU limit |
| Reports | Markdown and HTML in `evals/reports/`, with each measure compared with the previous run and every failing point listed with the transcript around it |
| **Capturing real meetings** | `saras eval capture <meeting>` turns a real meeting into a scenario, with **every participant's name replaced** and Loknath marking the expected actions afterwards. Controlled by a **setting, `eval_capture`, off by default**, switched on or off in config and on the Settings page. With it off, the command refuses and no meeting is kept for evals. It also needs `keep_meetings` on for that meeting |

## 3. Features

- Scenario format and loader, with validation.
- The starting set of about 30 scenarios.
- Text runner, audio runner (Kokoro voices, mixing, captions), and the measures above.
- LLM judge for reply quality.
- Reports with comparison to the previous run.
- `saras eval [--fake] [--audio] [--only <name>]`, `saras eval capture <meeting>`.
- The `eval_capture` setting, in config and on Story 7's Settings page.
- CI job running `saras eval --fake`.

## 4. Build order

1. Scenario format, loader and validation.
2. Text runner with the scripted fake LLM; rule-based checks; `saras eval --fake`; CI job.
3. Write the starting scenarios.
4. Real-Gemini text runs and the LLM judge.
5. Reports and comparison.
6. Audio runner and its measures; GPU budget check.
7. `eval_capture` setting and `saras eval capture` with name replacement.

## 5. Definition of done

- [ ] `saras eval --fake` runs in CI on every PR, free, and fails if any check breaks
- [ ] About 30 scenarios cover every case in the Coverage row, including the four languages
- [ ] A reply that accepts a commitment fails the run
- [ ] Reports show every measure against the previous run and list each failing point with its context
- [ ] An audio run reports reply latency and interruption stop time
- [ ] An audio run that would pass the GPU budget is refused
- [ ] With `eval_capture` off, `saras eval capture` refuses and nothing is kept; with it on, a captured scenario has no real names
- [ ] The setting can be switched on the Settings page and in config
- [ ] The PR includes the first real text-run report

## 6. Not in this story

- Automatic tuning of prompts from eval results
- Running real (paid or GPU) evals in CI

## 7. Owner setup needed

None beyond earlier stories. Turn on `eval_capture` only if you want real meetings used as scenarios.
