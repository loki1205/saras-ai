# Handoff: Saras, Story 7 (Review Page, Voice Setup and Live Controls)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-07-review-page-and-controls.md and build Story 7 on top of Stories 1 to 6. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** Loknath controls Saras without the terminal: he sees and edits what Saras will say, manages notes and his voice, and, **during a meeting, can tell Saras to pause, stop taking notes or leave.**

**The test that proves it:** from the page on his computer, Loknath edits tomorrow's update, adds a blocker, records his voice and hears it back, then, in a live meeting, pauses Saras, resumes it, stops its notes and makes it leave.

Budget: about 15 hours. Free.

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Stack | **FastAPI** server inside `saras daemon` plus a small **React** app, served from the same port. Works on a phone-sized screen |
| Access | **Localhost only.** Saras is a local app; the page opens on the owner's own computer. (Phone access is an optional extra documented in Story 9, through a private network such as Tailscale, never the open internet) |
| Update before meetings | **Automatic.** Saras speaks the prepared update unless Loknath edits or cancels it. An hour before each meeting (when Story 4 prepares it) Loknath gets a short **"update ready" email** with the text and a link to the page |
| Live controls | Three controls while Saras is in a meeting: **Pause**, **Stop notes**, **Leave**. Defined in the next three rows |
| Pause | Saras **stops speaking and stops recording** but stays in the call. **Resume** restarts both. The gap is marked in the transcript and briefing ("paused 10:05 to 10:12"). Saras posts no chat line for pause |
| Stop notes | **Recording and transcript-keeping stop for the rest of the meeting.** Saras can still give the update and answer (the brain keeps only a short rolling window in memory, never saved). The briefing covers everything up to that point and says when notes stopped. Saras posts a chat line: "Saras has stopped taking notes." |
| Leave | Saras **leaves at once**, then sends the briefing for what it captured |
| Where controls work | 1. The page (a live panel while a meeting is on). 2. The CLI: `saras pause`, `resume`, `stop-notes`, `leave`. 3. **Meeting chat**, from Loknath only (matched by his display names): `saras pause`, `saras resume`, `saras stop notes`, `saras leave`. 4. **Spoken**, by Loknath in the meeting: "Saras, pause", "Saras, stop taking notes", "Saras, you can leave" |
| Others asking | If **any other participant** asks Saras, by voice or chat, to stop recording or to leave, Saras **does it** (stop notes, or leave) and says so in the briefing. It never argues |
| Speed | Every control takes effect within **about 2 seconds**; Pause and Leave also stop any speech at once through Story 1's `stop()` |

## 3. Features

Pages:
- **Upcoming:** next meetings from Story 6, each with Skip, join mode (signed in or guest) and notetaker-only switches.
- **Live:** shown while Saras is in a meeting: meeting name, mode (stand-in or notetaker), elapsed time, last few transcript lines (unless notes are stopped), and the Pause / Resume, Stop notes and Leave buttons.
- **Update:** the prepared update for the next meeting: edit, regenerate, cancel. Shows when and from what it was prepared.
- **Notes:** add a note, add a blocker, clear blockers, list by day.
- **Voice:** upload a recording or record one in the browser (with a short script to read), the quality check from Story 2, and a "hear it" button that plays a test sentence in the cloned voice.
- **Briefings:** the last 30 days, opened in the page.
- **Settings:** repos, display names, chime-in limit, GPU and Gemini budgets, keep-meetings switch.

Also:
- **"Update ready" email** through Story 5's sender.
- **Control service** used by the page, the CLI, meeting chat and spoken requests alike, so all four behave the same.
- **Chat command reader** on Story 1's meeting chat; **spoken requests** detected by Story 3's brain as a fifth action, `control`, routed to the control service.

## 4. Build order

1. Control service with the three controls and their effects on the pipeline, transcript and briefing (tested with Stories 1 to 3's fakes).
2. CLI control commands.
3. Meeting chat commands, Loknath-only, and others' requests to stop recording or leave.
4. Spoken control requests through the brain.
5. FastAPI server in the daemon: endpoints for meetings, update, notes, voice, briefings, settings, controls; a live-events stream for the Live page.
6. React app with the seven pages; phone-sized layout.
7. "Update ready" email.
8. Browser recording for the voice sample.

## 5. Definition of done

- [ ] `pytest` passes with no network; the React app builds; API tests cover every endpoint
- [ ] Pause stops speech and recording within about 2 seconds; Resume restarts both; the gap shows in the transcript and briefing
- [ ] Stop notes stops recording for the rest of the meeting, Saras can still answer, nothing after that point is saved, and the chat line is posted
- [ ] Leave leaves within about 2 seconds and the briefing still arrives
- [ ] All three work from the page, the CLI, Loknath's chat messages and Loknath's spoken requests
- [ ] A chat command from anyone other than Loknath does not pause Saras, but **anyone** asking it to stop recording or to leave is obeyed and noted in the briefing
- [ ] Editing the update on the page changes what Saras says; cancelling it makes Saras skip the update
- [ ] The "update ready" email arrives an hour before with the text and the link
- [ ] A voice sample recorded in the browser passes the quality check, and "hear it" plays the cloned voice
- [ ] The page is usable on a phone-sized screen
- [ ] The server listens on localhost only

## 6. Not in this story

- Phone access through a private network: documented in Story 9
- Push notifications or a mobile app
- Editing past transcripts

## 7. Owner setup needed

None beyond earlier stories.
