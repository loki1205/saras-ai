# Handoff: Saras, Story 4 (Work Context)

This handoff lives in `handoffs/`. It is built automatically when its GitHub issue gets the `build` label (see `handoffs/README.md`), or by hand by telling Claude Code:

> Read handoffs/story-04-work-context.md and build Story 4 on top of Stories 1 to 3. Follow the build order and run the tests after each step.

- PRD: https://claude.ai/artifact/GXpvvB2smRvCVKRe5cE6oA

## 1. What we are building

**Goal:** Saras knows what Loknath has been working on, from GitHub and from his own notes. It prepares his standup update an hour before the meeting, and gives the brain (Story 3) the context it needs to answer questions and to chime in.

**The test that proves it:** with a few notes written and some GitHub activity on the chosen repos, `saras prepare` writes a sensible Yesterday / Today / Blockers update to `update.md`, and `saras attend` answers "did the auth PR get merged?" correctly.

Budget: about 20 hours. Gemini is the only paid part (a request or two per meeting).

## 2. Decisions already made

| Topic | Decision |
| --- | --- |
| Sources | **GitHub and Loknath's notes** only. No Azure DevOps or Slack |
| Which repos | **Only a list Loknath chooses** (`saras repos add owner/name`). Activity in any other repo is ignored and never mentioned, so personal repo names are not read out in work meetings |
| GitHub access | A **fine-grained, read-only** personal access token limited to the chosen repos (Contents, Pull requests, Issues, Metadata: read). Saras can never change anything on GitHub |
| What it reads | Loknath's commits, pull requests he opened, merged or reviewed (with their state), issues he opened, closed or was assigned, and review comments on his PRs |
| Time window for the update | **Since the last working day**: Monday covers Friday to Sunday. Working days configurable (default Monday to Friday) |
| Notes | Free text, stored locally with a timestamp. `saras note "..."` adds one; `saras note --blocker "..."` marks a blocker that **stays active until cleared** (`saras note --clear <id>`). Notes can carry context and wishes for meetings ("if the deploy comes up, say infra is blocking it"); Story 3 already treats them as Loknath's instructions |
| The update | **Yesterday / Today / Blockers**, about 30 seconds spoken (at most about 80 words), **third person** ("Loknath merged the auth fix"). PRs and issues described in plain words, not numbers. **Today** comes from notes; with no note, from his open PRs and assigned issues ("Loknath is continuing the auth PR"). **Blockers** come from active blocker notes; none → "No blockers" |
| When it is prepared | **An hour before the meeting.** Story 4 provides `saras prepare` (run by hand, or with `--for <time>`); Story 6 schedules it from the calendar |
| Review | The update is written to `update.md`; Loknath can edit it, and Saras speaks whatever is in the file at meeting time. If he edited it, Saras keeps his wording. (A review page comes in Story 7) |
| Context for the brain | A compact **work context**: the last **14 days** of activity on the chosen repos plus all notes in that window and every active blocker, summarised to keep the prompt small. Rebuilt at prepare time and again when Saras joins |
| Prompt size | The work context stays under about 4,000 tokens; older or less relevant items are summarised first |

## 3. Features

- **Repos list:** `saras repos add | remove | list`, stored in config.
- **GitHub reader:** collects the activity above for the chosen repos and time window, through the GitHub API with the read-only token; handles pagination and rate limits; caches results for 10 minutes.
- **Notes store:** local SQLite file. `saras note`, `saras note --blocker`, `saras note --clear <id>`, `saras notes [--days N]`.
- **Update writer:** builds the Yesterday / Today / Blockers update with Gemini from activity and notes, following section 2; writes `update.md` with a header showing when it was prepared and from what.
- **`saras prepare [--for <time>]`:** prepares now, or waits and prepares an hour before the given time.
- **Work context builder** for the brain; Story 3's reading of `notes.md` and `update.md` is replaced by the notes store and the work context.
- **`saras context`:** prints the work context the brain will see, so Loknath can check it.

## 4. Build order

1. Notes store and the `saras note` / `notes` commands.
2. Repos list and config.
3. GitHub reader with a **fake GitHub** (recorded API responses) for tests.
4. Working-day window logic.
5. Work context builder and its size limit.
6. Update writer (scripted fake LLM in tests) and `update.md`, keeping Loknath's edits.
7. `saras prepare` with `--for`.
8. Wire the work context and notes into Story 3's brain; `saras context`.
9. Live test, skipped unless `SARAS_GITHUB_TOKEN`, `GEMINI_API_KEY` and a test repo are set.

## 5. Definition of done

- [ ] `pytest` passes with no network, using fake GitHub and the scripted LLM
- [ ] Activity in a repo not on the list never appears in the update, the work context or anything Saras says
- [ ] On a Monday, the update covers Friday to Sunday
- [ ] An active blocker note appears under Blockers until it is cleared
- [ ] With no "today" note, Today comes from open PRs and assigned issues
- [ ] The update is at most about 80 words, in the third person, with no PR or issue numbers
- [ ] If Loknath edits `update.md`, Saras speaks his version
- [ ] The work context stays under the size limit with 14 days of busy activity
- [ ] In a scenario test, "did the auth PR get merged?" is answered correctly from the work context
- [ ] A note like "if the deploy comes up, say infra is blocking it" reaches the brain
- [ ] The GitHub token is read-only and never logged

## 6. Not in this story

- Azure DevOps, Slack or other sources
- Scheduling `saras prepare` from the calendar: Story 6
- The review page for notes and the update: Story 7
- Emailing the update for review

## 7. Owner setup needed

- A **fine-grained personal access token** on GitHub, read-only, limited to the repos Saras should use, as `SARAS_GITHUB_TOKEN` in `.env` (not `GITHUB_TOKEN`, which GitHub Actions sets itself). Repos in an organisation may need the organisation to approve the token.
- `saras repos add` for each repo.
