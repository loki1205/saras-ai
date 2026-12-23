"""Budget guard: record every GPU session locally and estimate the month's spend.

The file holds one JSON event per line: {"event": "start"|"activity"|"end", "ts": <unix seconds>}.
A session with no explicit end is assumed to have scaled to zero `idle_seconds` after its last
activity, which is what the Modal app is configured to do. It holds no audio and no secrets.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..settings import Settings


class BudgetExceeded(Exception):
    pass


@dataclass(frozen=True)
class Usage:
    month: str  # "2026-12"
    sessions: int
    hours: float
    estimated_usd: float
    limit_usd: float

    @property
    def over_limit(self) -> bool:
        return self.estimated_usd >= self.limit_usd


def usage_file(settings: Settings) -> Path:
    return settings.state_dir / "gpu-usage.jsonl"


class UsageLog:
    def __init__(self, path: Path, idle_seconds: float = 300, hourly_usd: float = 0.59, limit_usd: float = 25.0):
        self.path, self.idle_seconds = path, idle_seconds
        self.hourly_usd, self.limit_usd = hourly_usd, limit_usd

    @classmethod
    def for_settings(cls, s: Settings) -> UsageLog:
        return cls(usage_file(s), s.gpu_idle_seconds, s.gpu_hourly_usd, s.monthly_limit_usd)

    def _write(self, event: str, ts: float | None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"event": event, "ts": time.time() if ts is None else ts}) + "\n")

    def start(self, ts: float | None = None) -> None:
        self._write("start", ts)

    def activity(self, ts: float | None = None) -> None:
        self._write("activity", ts)

    def end(self, ts: float | None = None) -> None:
        self._write("end", ts)

    def _events(self) -> list[dict]:
        if not self.path.is_file():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn line must never block a meeting
        return out

    def sessions(self, now: float | None = None) -> list[tuple[float, float]]:
        """(start, end) of each GPU session, in unix seconds."""
        now = time.time() if now is None else now
        out: list[tuple[float, float]] = []
        cur: list[float] | None = None  # [start, last_activity]

        def close(end: float | None) -> None:
            nonlocal cur
            if cur is not None:
                implied = cur[1] + self.idle_seconds
                out.append((cur[0], min(end, implied) if end is not None else min(now, implied)))
                cur = None

        for e in self._events():
            ts = float(e["ts"])
            if e["event"] == "start":
                close(ts)  # a new start means the previous container was gone or replaced
                cur = [ts, ts]
            elif e["event"] == "activity" and cur is not None:
                cur[1] = max(cur[1], ts)
            elif e["event"] == "end" and cur is not None:
                out.append((cur[0], max(cur[0], ts)))  # an explicit end (`saras cool`) wins
                cur = None
        close(None)
        return out

    def month_usage(self, now: float | None = None) -> Usage:
        now = time.time() if now is None else now
        month = datetime.fromtimestamp(now, UTC).strftime("%Y-%m")
        secs, count = 0.0, 0
        for a, b in self.sessions(now):
            if datetime.fromtimestamp(a, UTC).strftime("%Y-%m") == month:
                secs, count = secs + (b - a), count + 1
        hours = secs / 3600
        return Usage(month, count, hours, round(hours * self.hourly_usd, 2), self.limit_usd)

    def check(self, now: float | None = None) -> Usage:
        """Raise BudgetExceeded once the month's estimate has reached the limit."""
        u = self.month_usage(now)
        if u.over_limit:
            raise BudgetExceeded(
                f"This month's estimated GPU spend (${u.estimated_usd:.2f}) has reached the limit of "
                f"${u.limit_usd:.2f}, so `saras warm` will not start the GPU. Raise `monthly_limit_usd` "
                "in saras.toml only if you are sure."
            )
        return u
