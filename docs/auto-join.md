# Calendar and auto-join (Story 6)

`saras daemon` makes Saras run on its own.

## What marks a meeting

You **invite Saras's Google account** to it. Events on **Saras's own calendar** with a Google Meet link are the meetings to attend; Saras never reads your calendar. Saras accepts the invite so the organiser sees it is coming. For organisations that cannot invite outside accounts, `saras schedule <meet-url> <time>` adds a one-off meeting.

The calendar is read every 5 minutes (and when the daemon starts) through the Google Calendar API, using an OAuth refresh token from `saras calendar connect` (kept in `~/.saras/google-calendar-token.json`, mode 600, never logged; errors never contain tokens).

## Timeline for each meeting

| When | What |
| --- | --- |
| 60 min before | Prepare the update (Story 4) |
| 3 min before | Warm the GPU (Story 2) |
| Start | Join (Story 1: signed in, guest if Google blocks it) and take part (Story 3) |
| After | Leave by Story 1's rules, send the briefing (Story 5), cool the GPU (unless another meeting is about to need it) |

Jobs live in `~/.saras/schedule.db` (SQLite), so a restart resumes the schedule. Recurring meetings are handled instance by instance.

## Rules

- **Late start:** a marked meeting under way for under 10 minutes is joined at once when the daemon starts (the update is prepared on the spot). Older ones are skipped and you get an email.
- **One at a time:** of overlapping meetings Saras attends the one that starts first; for the other you get an email saying it was skipped and why. A meeting that has been attended keeps its slot even if it ended early.
- **Zoom and Teams:** skipped in v1, with a short email.
- **Changes:** cancelled or declined events drop their jobs; moved events are rescheduled, at the next poll. `saras skip` is for your own say-so and sticks.
- **Skip notices** are emailed through the same Gmail account as briefings; if it is not set up they are only shown by `saras upcoming`.

## Notetaker mode (you are in the meeting)

Saras looks at the participant list for any of your `owner.display_names` (exact match, ignoring case and extra spaces; Saras's own name, which contains yours, never counts). Until it has looked, Saras stays silent. If you are there:

- Saras never speaks (no introduction, update, answers or chime-ins), posts one chat line ("Ada is here, so Saras is just taking notes"), keeps transcribing and still emails the briefing, which says you were present.
- The block is in code: the brain does not respond, and `speak()` on the adapter and the session return a finished handle without sending any audio.
- If you **join mid-meeting**, Saras goes silent at once, stopping any speech. If you **leave** before the end, Saras stands in again and says so in the chat.

## Testing

`pytest` uses a fake clock, a fake Calendar API (and a fake Google HTTP server for the real client), the fake Attendee and a fake SMTP server. The live test `tests/test_auto_live.py` is skipped unless `SARAS_GOOGLE_CLIENT_FILE`, `SARAS_TEST_CALENDAR_MEET` and a connected calendar are present.
