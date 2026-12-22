"""The job store: meetings and their jobs in SQLite, so a restart resumes the schedule."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .model import ACTIVE, JOB_ORDER, PENDING, Job, Meeting

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
  id TEXT PRIMARY KEY, title TEXT, url TEXT, start REAL, end REAL, source TEXT, event_id TEXT,
  state TEXT, skip_kind TEXT, reason TEXT, accepted INTEGER, notified INTEGER);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id TEXT, kind TEXT, due REAL, state TEXT,
  UNIQUE(meeting_id, kind));
"""
COLS = "id,title,url,start,end,source,event_id,state,skip_kind,reason,accepted,notified,join_mode,notetaker_only"


def _meeting(r) -> Meeting:
    return Meeting(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], bool(r[10]), bool(r[11]), r[12] or "signed_in", bool(r[13]))


class JobStore:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=10, check_same_thread=False)  # the web app reads it from its own thread in tests
        self.db.executescript(SCHEMA)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(meetings)")}
        for col, ddl in (("join_mode", "TEXT DEFAULT 'signed_in'"), ("notetaker_only", "INTEGER DEFAULT 0")):  # stores from before Story 7
            if col not in have:
                self.db.execute(f"ALTER TABLE meetings ADD COLUMN {col} {ddl}")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # ---- meetings ----------------------------------------------------------------

    def put_meeting(self, m: Meeting) -> None:
        self.db.execute(f"INSERT OR REPLACE INTO meetings ({COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (m.id, m.title, m.url, m.start, m.end, m.source, m.event_id, m.state, m.skip_kind, m.reason,
                         int(m.accepted), int(m.notified), m.join_mode, int(m.notetaker_only)))
        self.db.commit()

    def get_meeting(self, mid: str) -> Meeting | None:
        r = self.db.execute(f"SELECT {COLS} FROM meetings WHERE id=?", (mid,)).fetchone()
        return _meeting(r) if r else None

    def meetings(self, states: tuple[str, ...] | None = None, since: float | None = None) -> list[Meeting]:
        q, args = f"SELECT {COLS} FROM meetings", []
        where = []
        if states:
            where.append(f"state IN ({','.join('?' * len(states))})")
            args += list(states)
        if since is not None:
            where.append("end >= ?")
            args.append(since)
        rows = self.db.execute(q + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY start, id", args).fetchall()
        return [_meeting(r) for r in rows]

    def active(self) -> list[Meeting]:
        return self.meetings(ACTIVE)

    def set_state(self, mid: str, state: str, skip_kind: str = "", reason: str = "") -> None:
        self.db.execute("UPDATE meetings SET state=?, skip_kind=?, reason=? WHERE id=?", (state, skip_kind, reason, mid))
        self.db.commit()

    def set_options(self, mid: str, join_mode: str | None = None, notetaker_only: bool | None = None) -> None:
        if join_mode is not None:
            if join_mode not in ("signed_in", "guest"):
                raise ValueError("join mode must be signed_in or guest")
            self.db.execute("UPDATE meetings SET join_mode=? WHERE id=?", (join_mode, mid))
        if notetaker_only is not None:
            self.db.execute("UPDATE meetings SET notetaker_only=? WHERE id=?", (int(notetaker_only), mid))
        self.db.commit()

    def mark(self, mid: str, **flags: bool) -> None:
        for k, v in flags.items():
            if k not in ("accepted", "notified"):
                raise ValueError(k)
            self.db.execute(f"UPDATE meetings SET {k}=? WHERE id=?", (int(v), mid))
        self.db.commit()

    # ---- jobs --------------------------------------------------------------------

    def replace_jobs(self, mid: str, times: dict[str, float]) -> None:
        """The meeting's jobs become exactly these, all pending."""
        self.db.execute("DELETE FROM jobs WHERE meeting_id=?", (mid,))
        for kind, due in times.items():
            self.db.execute("INSERT INTO jobs (meeting_id,kind,due,state) VALUES (?,?,?,?)", (mid, kind, due, PENDING))
        self.db.commit()

    def drop_jobs(self, mid: str) -> None:
        self.db.execute("DELETE FROM jobs WHERE meeting_id=?", (mid,))
        self.db.commit()

    def jobs_of(self, mid: str) -> list[Job]:
        rows = self.db.execute("SELECT id,meeting_id,kind,due,state FROM jobs WHERE meeting_id=?", (mid,)).fetchall()
        return sorted((Job(*r) for r in rows), key=lambda j: JOB_ORDER.index(j.kind))

    def pending_jobs(self) -> list[Job]:
        rows = self.db.execute("SELECT id,meeting_id,kind,due,state FROM jobs WHERE state=? ORDER BY due,id", (PENDING,)).fetchall()
        return [Job(*r) for r in rows]

    def set_job(self, job_id: int, state: str) -> None:
        self.db.execute("UPDATE jobs SET state=? WHERE id=?", (state, job_id))
        self.db.commit()

    def reset_running_jobs(self) -> int:
        cur = self.db.execute("UPDATE jobs SET state=? WHERE state='running'", (PENDING,))
        self.db.commit()
        return cur.rowcount
