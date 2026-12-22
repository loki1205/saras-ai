"""`saras upcoming`, `saras schedule` and `saras skip`: they work on the job store the daemon uses."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..meet import MEET_URL
from ..settings import Settings
from ..work.prepare import parse_for
from .model import ACTIVE, CANCELLED, DONE, FAILED, RUNNING, SCHEDULED, SKIP_USER, SKIPPED, Meeting, job_times
from .store import JobStore
from .sync import resolve_conflicts


def short(mid: str) -> str:
    return hashlib.sha1(mid.encode()).hexdigest()[:6]


def schedule_meeting(settings: Settings, store: JobStore, url: str, when: str, now: datetime, minutes: float = 60) -> Meeting:
    """Add a one-off meeting without an invite. `when` is HH:MM (next occurrence) or YYYY-MM-DDTHH:MM, in the owner's time zone."""
    if not MEET_URL.match(url.strip()):
        raise ValueError(f"Not a Google Meet link: {url!r} (expected https://meet.google.com/abc-defg-hij). Zoom and Teams are not supported yet.")
    start = parse_for(when, now.astimezone(ZoneInfo(settings.owner.time_zone))).timestamp()
    mid = f"manual-{short(url.strip() + str(start))}"
    m = Meeting(mid, f"Meeting {url.strip().rsplit('/', 1)[-1]}", url.strip(), start, start + minutes * 60, source="manual")
    store.put_meeting(m)
    store.replace_jobs(mid, job_times(start, settings.prepare_lead_minutes, settings.warm_lead_minutes))
    resolve_conflicts(settings, store)
    return store.get_meeting(mid)


def find_meeting(store: JobStore, ref: str, now: float) -> Meeting:
    """A meeting by `next`, its code from `saras upcoming`, its id (or the start of it) or a unique piece of its title."""
    live = store.meetings(since=now - 3600)
    if ref == "next":
        nxt = [m for m in live if m.state in ACTIVE]
        if not nxt:
            raise ValueError("There is no upcoming meeting.")
        return nxt[0]
    low = ref.lower()
    for test in (lambda m: m.id == ref or short(m.id) == low, lambda m: m.id.startswith(ref), lambda m: low in m.title.lower()):
        hits = [m for m in live if test(m)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ValueError(f"{ref!r} matches several meetings ({', '.join(f'{short(m.id)} {m.title}' for m in hits)}); use the code from `saras upcoming`.")
    raise ValueError(f"No upcoming meeting matches {ref!r}. See: saras upcoming")


def skip_meeting(store: JobStore, ref: str, now: float) -> Meeting:
    m = find_meeting(store, ref, now)
    if m.state not in ACTIVE:
        raise ValueError(f"{m.title!r} is already {m.state}; nothing to skip.")
    store.drop_jobs(m.id)
    store.set_state(m.id, SKIPPED, SKIP_USER, "You asked Saras to skip it.")
    return store.get_meeting(m.id)


def upcoming_lines(settings: Settings, store: JobStore, now: float) -> list[str]:
    tz = ZoneInfo(settings.owner.time_zone)
    lines = []
    for m in store.meetings(since=now):
        if m.state in (DONE, CANCELLED) and m.start < now:
            continue
        if m.state == CANCELLED:
            continue
        what = {SCHEDULED: "will join", RUNNING: "in it now", SKIPPED: "skipped", FAILED: "failed", DONE: "done"}.get(m.state, m.state)
        jobs = ""
        if m.state == SCHEDULED:
            due = {j.kind: j.due for j in store.jobs_of(m.id) if j.state == "pending"}
            jobs = "  [" + ", ".join(f"{k} {datetime.fromtimestamp(t, tz):%H:%M}" for k, t in due.items()) + "]" if due else ""
        lines.append(f"{short(m.id)}  {m.when(settings.owner.time_zone)}  {what:<9} {m.title}{jobs}" + (f"\n        {m.reason}" if m.reason else ""))
    return lines
