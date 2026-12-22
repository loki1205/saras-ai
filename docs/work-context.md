# Work context (Story 4)

Saras knows what you have been working on from two places only: **GitHub** (the repos you choose) and **your notes**.

## Setup

1. A fine-grained, read-only GitHub token for the chosen repos (Contents, Pull requests, Issues, Metadata: read) in `.env` as `SARAS_GITHUB_TOKEN`. Saras only ever sends GET requests; it cannot change anything on GitHub. The token is never logged.
2. `saras repos add owner/name` for each repo (stored in `saras.toml`, `[github] repos`). Activity in any other repo is never requested, never put in the update or the context, and never spoken.

## Notes

`saras note "text"`, `saras note --blocker "text"`, `saras note --clear <id>`, `saras notes [--days N]`. Notes live in `notes.db` in the state folder (`~/.saras`). A blocker stays active until cleared. Notes may hold wishes for meetings; the brain treats them as your instructions, within its rules.

## The update: `saras prepare [--for HH:MM] [--out file] [--force]`

- Covers **since the last working day** (`[work] working_days`): on Monday, Friday to Sunday.
- Writes `update.md`: **Yesterday / Today / Blockers**, at most about 80 words, third person, no PR or issue numbers. Blockers come from active blocker notes ("No blockers" otherwise, enforced in code). With no note to plan today from, Today comes from your open PRs and assigned issues.
- A header comment shows when it was prepared and from what. **Edit the file freely**: Saras speaks whatever is in it, and `prepare` leaves an edited file alone (`--force` rewrites it). An edited file from an earlier day is saved as `update.md.bak` and replaced.
- `--for 10:00` waits and prepares an hour before that time (right away if it is less than an hour away). Story 6 will schedule this from the calendar.
- If Gemini is unavailable or breaks the rules (first person, empty), a plain fact-based update is written instead. If GitHub is unreachable, the update uses notes only and says so.

## The work context: `saras context`

What the brain sees (rebuilt when Saras joins): active blockers, open PRs and assigned issues, notes and GitHub activity from the last 14 days. It is kept under about 4,000 tokens by summarising the oldest activity first (blockers and recent items are kept). GitHub results are cached for 10 minutes.

## Tests

`pytest` uses a fake GitHub (`tests/fake_github.py`) and a scripted LLM. `tests/test_work_live.py` runs against the real services when `SARAS_GITHUB_TOKEN`, `GEMINI_API_KEY` and `SARAS_TEST_GITHUB_REPO` are set.
