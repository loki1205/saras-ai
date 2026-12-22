"""A fake Calendar API with the same interface the daemon uses (no network)."""

from __future__ import annotations

from datetime import datetime

from saras.auto.gcal import CalEvent, parse_event


class FakeCalendar:
    def __init__(self, events: list[dict] | None = None):
        self.events: list[dict] = list(events or [])
        self.accepted: list[str] = []
        self.fail = False
        self.listed = 0

    def put(self, raw: dict) -> None:
        self.events = [e for e in self.events if e["id"] != raw["id"]] + [raw]

    def cancel(self, eid: str) -> None:
        for e in self.events:
            if e["id"] == eid:
                e["status"] = "cancelled"

    def remove(self, eid: str) -> None:
        self.events = [e for e in self.events if e["id"] != eid]

    async def list_events(self, time_min: float, time_max: float) -> list[dict]:
        self.listed += 1
        if self.fail:
            from saras.auto.gcal import CalendarError
            raise CalendarError("calendar down")
        out = []
        for e in self.events:
            p = parse_event(e)
            if p and (p.cancelled or (p.end >= time_min and p.start <= time_max)):
                out.append(e)
        return out

    async def accept(self, event: CalEvent) -> None:
        self.accepted.append(event.id)
        for e in self.events:
            if e["id"] == event.id:
                for a in e.get("attendees", []):
                    if a.get("self"):
                        a["responseStatus"] = "accepted"

    async def close(self) -> None:
        pass


def iso(epoch: float, tz: str = "Europe/Oslo") -> str:
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(epoch, ZoneInfo(tz)).isoformat()
