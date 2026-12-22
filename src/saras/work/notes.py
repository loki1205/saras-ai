"""The owner's notes: free text in a local SQLite file. Blocker notes stay active until cleared."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path


@dataclass(frozen=True)
class Note:
    id: int
    created: datetime  # timezone-aware
    text: str
    blocker: bool = False
    cleared: datetime | None = None

    @property
    def active_blocker(self) -> bool:
        return self.blocker and self.cleared is None


class NotesStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, "
            "text TEXT NOT NULL, blocker INTEGER NOT NULL DEFAULT 0, cleared TEXT)")
        self._db.commit()

    def add(self, text: str, blocker: bool = False, now: datetime | None = None) -> Note:
        text = text.strip()
        if not text:
            raise ValueError("A note can't be empty.")
        created = (now or datetime.now(UTC)).astimezone(UTC)
        cur = self._db.execute("INSERT INTO notes (created, text, blocker) VALUES (?, ?, ?)",
                               (created.isoformat(), text, int(blocker)))
        self._db.commit()
        return Note(cur.lastrowid, created, text, blocker)

    def clear(self, note_id: int, now: datetime | None = None) -> Note:
        """Clear a blocker note. Clearing a plain note, or one already cleared, is an error."""
        n = self.get(note_id)
        if n is None:
            raise ValueError(f"No note with id {note_id}.")
        if not n.blocker:
            raise ValueError(f"Note {note_id} is not a blocker; only blockers are cleared.")
        if n.cleared is not None:
            raise ValueError(f"Blocker {note_id} is already cleared.")
        self._db.execute("UPDATE notes SET cleared = ? WHERE id = ?",
                         ((now or datetime.now(UTC)).astimezone(UTC).isoformat(), note_id))
        self._db.commit()
        return self.get(note_id)

    def get(self, note_id: int) -> Note | None:
        r = self._db.execute("SELECT id, created, text, blocker, cleared FROM notes WHERE id = ?", (note_id,)).fetchone()
        return _row(r) if r else None

    def recent(self, days: int, now: datetime | None = None) -> list[Note]:
        """Notes created in the last `days` days, oldest first."""
        since = ((now or datetime.now(UTC)) - timedelta(days=days)).astimezone(UTC).isoformat()
        rows = self._db.execute("SELECT id, created, text, blocker, cleared FROM notes WHERE created >= ? ORDER BY created, id",
                                (since,)).fetchall()
        return [_row(r) for r in rows]

    def since(self, start: datetime) -> list[Note]:
        rows = self._db.execute("SELECT id, created, text, blocker, cleared FROM notes WHERE created >= ? ORDER BY created, id",
                                (start.astimezone(UTC).isoformat(),)).fetchall()
        return [_row(r) for r in rows]

    def active_blockers(self) -> list[Note]:
        rows = self._db.execute("SELECT id, created, text, blocker, cleared FROM notes WHERE blocker = 1 AND cleared IS NULL "
                                "ORDER BY created, id").fetchall()
        return [_row(r) for r in rows]

    def close(self) -> None:
        self._db.close()


def _row(r) -> Note:
    return Note(r[0], datetime.fromisoformat(r[1]), r[2], bool(r[3]), datetime.fromisoformat(r[4]) if r[4] else None)
