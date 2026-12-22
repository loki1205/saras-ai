"""Turn calendar events into meetings and jobs: new, moved, cancelled, conflicting, not on Meet."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from ..logs import log
from ..settings import Settings
from .gcal import CalendarApi, CalEvent, parse_event
from .model import (ACTIVE, CANCELLED, DONE, JOIN, RUNNING, SCHEDULED, SKIP_CONFLICT, SKIP_MISSED, SKIP_NOT_MEET, SKIPPED, Meeting, job_times)
from .store import JobStore

Notify = Callable[[Meeting], Awaitable[bool]]  # send the skip notice; True once it is sent


def event_id(ev: CalEvent) -> str:
    return f"cal-{ev.id}"


MAX_LOOKBACK_S = 24 * 3600


async def sync_calendar(settings: Settings, store: JobStore, api: CalendarApi, now: float, notify: Notify | None = None,
                        down_since: float | None = None) -> dict:
    """Read Saras's calendar once and bring the store in line. Returns counts for logging.

    `down_since`: when Saras was last running before a gap (the computer was off or asleep). Meetings that were over by the time
    it came back, and that it never knew about, are recorded as missed so the owner gets an email about each."""
    lo, hi = now - settings.late_start_minutes * 60 - 3600, now + settings.calendar_horizon_hours * 3600
    if down_since:
        lo = min(lo, max(down_since, now - MAX_LOOKBACK_S))
    events = [e for e in map(parse_event, await api.list_events(lo, hi)) if e]
    stats = {"new": 0, "moved": 0, "cancelled": 0, "skipped": 0}
    seen: set[str] = set()
    for ev in events:
        seen.add(event_id(ev))
        await _apply(settings, store, api, ev, now, stats, down_since)
    # an event that vanished from the window while it still lies inside it was deleted
    for m in store.meetings((SCHEDULED,)):
        if m.source == "calendar" and m.id not in seen and lo <= m.start <= hi:
            _cancel(store, m, "removed from the calendar", stats)
    resolve_conflicts(settings, store, stats)
    if notify:
        await send_notices(store, notify)
    if any(stats.values()):
        log.info("calendar: %s", ", ".join(f"{v} {k}" for k, v in stats.items() if v))
    return stats


def _cancel(store: JobStore, m: Meeting, why: str, stats: dict) -> None:
    store.drop_jobs(m.id)
    store.set_state(m.id, CANCELLED, reason=why)
    stats["cancelled"] += 1
    log.info("meeting %r dropped: %s", m.title, why)


async def _apply(settings: Settings, store: JobStore, api: CalendarApi, ev: CalEvent, now: float, stats: dict,
                 down_since: float | None = None) -> None:
    mid = event_id(ev)
    m = store.get_meeting(mid)
    if ev.cancelled or ev.response == "declined":
        if m and m.state in (SCHEDULED, SKIPPED):
            _cancel(store, m, "cancelled" if ev.cancelled else "Saras declined it", stats)
        return
    if m and m.state not in (SCHEDULED, SKIPPED, CANCELLED):
        return  # under way or finished: leave it alone
    if m and m.state == SKIPPED and m.skip_kind not in (SKIP_CONFLICT, SKIP_NOT_MEET):
        return  # skipped by the owner, or missed: stays so
    if m and m.state == SKIPPED and m.skip_kind == SKIP_CONFLICT and (m.start, m.end) == (ev.start, ev.end):
        store.put_meeting(replace(m, title=ev.title))  # still clashing or not: resolve_conflicts decides
        return
    if ev.end <= now:
        if m is None and down_since and ev.url and ev.end > down_since and ev.start >= now - MAX_LOOKBACK_S:
            reason = "Saras was not running while this meeting took place (the computer was probably off or asleep)."
            store.put_meeting(Meeting(mid, ev.title, ev.url, ev.start, ev.end, "calendar", ev.id, state=SKIPPED, skip_kind=SKIP_MISSED,
                                      reason=reason))
            stats["skipped"] += 1
            log.warning("meeting %r was missed: %s", ev.title, reason)
        return  # over already
    if not ev.url and not ev.other:
        return  # an event without any video link is not a meeting to attend
    if m is None:
        m = Meeting(mid, ev.title, ev.url, ev.start, ev.end, "calendar", ev.id)
        stats["new"] += 1
    if ev.other and not ev.url:  # Zoom or Teams: not in v1
        m = replace(m, title=ev.title, start=ev.start, end=ev.end, state=SKIPPED, skip_kind=SKIP_NOT_MEET,
                    reason=f"{ev.other} links are not supported yet; Saras only joins Google Meet.")
        store.drop_jobs(mid)
        store.put_meeting(m)
        stats["skipped"] += 1
        return
    if ev.response == "needsAction" and not (m and m.accepted):
        try:
            await api.accept(ev)
            m = replace(m, accepted=True)
        except Exception as e:  # try again at the next poll; the meeting is still attended
            log.warning("could not accept %r: %s", ev.title, e)
    elif ev.response in ("accepted", "tentative"):
        m = replace(m, accepted=True)
    existing = store.get_meeting(mid)
    changed = existing is None or (existing.start, existing.end, existing.url, existing.state) != (ev.start, ev.end, ev.url, SCHEDULED)
    if existing is not None and (existing.start, existing.end) != (ev.start, ev.end):
        stats["moved"] += 1
        log.info("meeting %r moved to %s", ev.title, datetime.fromtimestamp(ev.start, ZoneInfo(settings.owner.time_zone)).strftime("%a %d %b %H:%M"))
    m = replace(m, title=ev.title, url=ev.url, start=ev.start, end=ev.end, state=SCHEDULED, skip_kind="", reason="")
    store.put_meeting(m)
    if changed:
        store.replace_jobs(mid, job_times(ev.start, settings.prepare_lead_minutes, settings.warm_lead_minutes))


def resolve_conflicts(settings: Settings, store: JobStore, stats: dict | None = None) -> None:
    """One meeting at a time: of overlapping meetings the one that starts first is attended, the others are skipped."""
    attended: list[Meeting] = []
    # a meeting already under way always wins; then the earliest start
    ordered = sorted(store.meetings((SCHEDULED, RUNNING, SKIPPED, DONE)), key=lambda m: (m.state not in (RUNNING, DONE), m.start, m.id))
    for m in ordered:
        if m.state == DONE:  # attended already (even if it ended early): it still holds its slot
            attended.append(m)
            continue
        if m.state == SKIPPED and m.skip_kind != SKIP_CONFLICT:
            continue
        clash = next((a for a in attended if m.start < a.end and a.start < m.end), None)
        if clash is None:
            attended.append(m)
            if m.state == SKIPPED:  # the meeting it clashed with is gone: attend it after all
                store.set_state(m.id, SCHEDULED)
                store.replace_jobs(m.id, job_times(m.start, settings.prepare_lead_minutes, settings.warm_lead_minutes))
            continue
        if m.state == RUNNING:
            continue
        reason = f"It overlaps {clash.title!r}, which starts first; Saras attends one meeting at a time."
        if m.state == SCHEDULED:
            store.drop_jobs(m.id)
            store.set_state(m.id, SKIPPED, SKIP_CONFLICT, reason)
            store.mark(m.id, notified=False)
            if stats is not None:
                stats["skipped"] += 1
        elif m.reason != reason:
            store.set_state(m.id, SKIPPED, SKIP_CONFLICT, reason)


async def send_notices(store: JobStore, notify: Notify) -> None:
    """Email the owner about skipped meetings (conflicts, Zoom and Teams links), once each."""
    for m in store.meetings((SKIPPED,)):
        if m.skip_kind in (SKIP_CONFLICT, SKIP_NOT_MEET, SKIP_MISSED) and not m.notified:
            try:
                if await notify(m):
                    store.mark(m.id, notified=True)
            except Exception as e:
                log.warning("could not send the skip notice for %r: %s", m.title, e)
