# Handoff: Saras, Story 6 (Calendar and Auto-join)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-06-calendar-and-auto-join.md and build Story 6 on top of Stories 1 to 5. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** Saras runs on its own. Loknath invites Saras's Google account to a meeting, and Saras prepares the update, warms the GPU, joins on time, takes part, leaves and sends the briefing, with no commands. If Loknath turns up himself, Saras becomes a silent notetaker.

**The test that proves it:** invite Saras to a Meet call 70 minutes ahead, leave `saras daemon` running, and everything happens on time without touching the laptop.

Budget: about 15 hours. Free.

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| How a meeting is marked | **Invite Saras's Google account** to it. Events on **Saras's own calendar** with a Google Meet link are the meetings to attend. Saras never reads Loknath's calendar |
| Calendar access | Google Calendar API on Saras's account through OAuth (desktop flow, run once), with a free Google Cloud project. Polled every **5 minutes**, plus at daemon start |
| Accepting | Saras **accepts** the invite, so the organiser sees it is coming |
| One-off meetings | `saras schedule <meet-url> <time>` adds a meeting without an invite (for organisations whose calendars can't invite outside accounts) |
| Timeline per meeting | **−60 min**: prepare the update (Story 4). **−3 min**: warm the GPU (Story 2). **Start time**: join (Story 1; signed in, guest if blocked). **After**: leave by Story 1's rules, send the briefing (Story 5), cool the GPU |
| Recurring meetings | Each instance is handled as its own meeting |
| Late start | If the daemon starts while a marked meeting is under way and less than **10 minutes** old, Saras joins at once (the update is prepared on the spot) |
| Conflicts | **One meeting at a time.** If two overlap, Saras attends the one that starts first and the other's briefing says it was skipped and why |
| Non-Meet links | Zoom or Teams links are skipped in v1; Loknath gets a short email saying so |
| Changes | Cancelled or moved events are followed: jobs are rescheduled or dropped at the next poll. `saras skip <meeting>` cancels Saras for one meeting |
| **Loknath is present** | Saras becomes a **silent notetaker**: it never speaks (no update, answers or chime-ins), posts one chat line ("Loknath is here, so Saras is just taking notes"), keeps transcribing, and still emails the briefing. Detected from Story 1's participant list by Loknath's configured display names (e.g. "Loknath Mishra"), never matching Saras itself |
| Presence changes | If Loknath **joins mid-meeting**, Saras switches to notetaker at once (stopping any speech). If he **leaves** before the end, Saras switches back to stand-in mode and posts a chat line saying so |
| Running | `saras daemon`: a long-running process with jobs stored in SQLite, so a restart resumes the schedule. Runs on the owner's computer, which must be on at meeting times; Story 9 adds start-on-login and keeping the computer awake for meetings |
| Time zone | All times in Loknath's configured time zone (default Asia/Kolkata); calendar times converted properly |

## 3. Features

- **Calendar reader:** OAuth set-up command `saras calendar connect`; poll Saras's calendar; find Meet links; accept invites; follow cancellations and moves.
- **Scheduler** with persisted jobs for prepare, warm, join; late-start and conflict rules.
- **Presence watcher:** matches participants against Loknath's display names; switches between stand-in and notetaker modes, mid-meeting too; notetaker mode is a flag the brain (Story 3) obeys, plus a hard block on Story 1's `speak()`.
- **Commands:** `saras daemon`, `saras upcoming`, `saras schedule <url> <time>`, `saras skip <meeting>`, `saras calendar connect`.
- **Skip notices** by email for conflicts and non-Meet links.

## 4. Build order

1. Job store and scheduler with a **fake clock**.
2. Calendar reader against a **fake Calendar API**; Meet link detection; accept.
3. Turning events into the per-meeting timeline; cancellations and moves.
4. Late start and conflicts.
5. Presence watcher and notetaker mode, with `speak()` blocked in code.
6. `saras daemon`, `upcoming`, `schedule`, `skip`, `calendar connect`.
7. Skip-notice emails through Story 5's sender.
8. Live test, skipped unless calendar credentials and a test event are set.

## 5. Definition of done

- [ ] `pytest` passes with no network, using the fake clock and fake Calendar API
- [ ] An invite with a Meet link produces prepare at −60, warm at −3 and join at the start time
- [ ] The invite is accepted
- [ ] A cancelled event drops its jobs; a moved event reschedules them
- [ ] Restarting the daemon keeps the schedule
- [ ] A meeting under way for less than 10 minutes is joined at once on daemon start
- [ ] Of two overlapping meetings, the first is attended and the other is reported as skipped
- [ ] A Zoom or Teams link is skipped with an email
- [ ] With Loknath present at join time, Saras never speaks, posts the notetaker chat line and still sends the briefing
- [ ] Loknath joining mid-meeting stops Saras speaking at once; Loknath leaving switches it back, with a chat line
- [ ] Saras is never mistaken for Loknath
- [ ] Calendar tokens are never logged

## 6. Not in this story

- Reading Loknath's own calendar
- Zoom and Teams
- Start-on-login and keep-awake: Story 9
- The review page: Story 7

## 7. Owner setup needed

- A free Google Cloud project with the Calendar API enabled and an OAuth client (desktop app), its file path as `SARAS_GOOGLE_CLIENT_FILE` in `.env`; then `saras calendar connect`, signing in as Saras's account.
- Your display names as they appear in meetings (`me.display_names` in config).
- Invite Saras's account to the meetings you want it at.
