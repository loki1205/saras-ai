"""Which stretch of time the update covers: since the last working day."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


def update_window(now: datetime, working_days: tuple[int, ...] = (0, 1, 2, 3, 4)) -> tuple[datetime, datetime]:
    """(start, end): from the start of the last working day before today's date up to `now`.

    On a Monday that is Friday 00:00 onwards, so it covers Friday to Sunday. `now` must be timezone-aware.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    day = now.date() - timedelta(days=1)
    for _ in range(7):
        if day.weekday() in working_days:
            break
        day -= timedelta(days=1)
    return datetime.combine(day, time.min, tzinfo=now.tzinfo), now


def local_now(time_zone: str, now: datetime | None = None) -> datetime:
    tz = ZoneInfo(time_zone)
    return (now.astimezone(tz)) if now else datetime.now(tz)
