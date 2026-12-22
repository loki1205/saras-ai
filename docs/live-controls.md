# Review page, voice setup and live controls (Story 7)

## The page

`saras daemon` serves a small React app (the `ui/` folder) and its API on `http://localhost:8787` (`[ui] port`). It listens on `127.0.0.1` only, answers only requests whose Host header is localhost, and refuses cross-site posts. Build it with `cd ui && npm install && npm run build`; the server reads `ui/dist`. The layout works on a phone-sized screen.

Endpoints (all under `/api`): `status`, `meetings` (+ `/{id}/skip`, `/{id}/options`), `live` (+ `/{pause|resume|stop-notes|leave}`, `/events` as server-sent events), `update` (GET, PUT, `/cancel`, `/restore`, `/regenerate`), `notes` (+ `/{id}/clear`, `blockers/clear`), `voice` (`/script`, `/check`, POST to save, `/hear`), `briefings`, `settings`. Code: `src/saras/web/`.

## Live controls

One service, `src/saras/live.py` (`LiveControl`), is used by the page, the CLI, meeting chat and spoken requests, so all four behave the same.

| Control | Effect |
| --- | --- |
| Pause | Stops speaking (through `stop()`) and recording; Saras stays in the call. Resume restarts both. The gap is marked in the transcript and the briefing (`paused 10:05 to 10:12`, recording time). No chat line |
| Stop notes | Recording stops for the rest of the meeting. Saras can still give the update and answer; the brain keeps only a short rolling window in memory, never saved. The briefing covers what came before and says when notes stopped. Chat line: "Saras has stopped taking notes." |
| Leave | Stops speaking, leaves at once, then the briefing is sent for what was captured |

Who may ask: through the page and CLI, the owner. In chat and by voice, **anyone** may ask Saras to stop recording or to leave (it does, and the briefing says who asked); only the owner (matched by `owner.display_names`) may pause or resume.

Spoken requests: plain phrases aimed at Saras ("Saras, pause", "Saras, stop taking notes", "Saras, you can leave") are caught without the LLM, so they take effect in about a second; subtler wording goes through the brain's fifth action, `control`. While paused, Saras still listens (nothing is kept) only so it can hear "Saras, resume".

## Update

The prepared update is `update.md` (Story 4). Saving on the page keeps the header, so it counts as an edit and is not overwritten. Cancel writes `update.md.cancelled`; Saras is then told not to give an update, and the marker is removed after that meeting or when a new update is written or regenerated. An hour before each meeting the "update ready" email goes out through Story 5's sender.

## Per-meeting options

The Upcoming page stores `join_mode` (signed in or guest) and `notetaker_only` per meeting in the job store. Notetaker-only keeps Saras muted whether or not the owner is present.
