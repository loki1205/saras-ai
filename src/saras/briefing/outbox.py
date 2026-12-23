"""The local outbox: every briefing is saved here first, so nothing is lost if email fails.

<state>/briefings/<meeting>/ holds briefing.html, briefing.txt, transcript.txt and status.json.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from ..brain.record import MeetingRecord
from ..settings import Settings
from .model import Briefing, transcript_text
from .render import subject, to_html, to_text


@dataclass
class Saved:
    id: str
    dir: Path
    subject: str
    html: str
    text: str
    transcript: str
    status: dict

    @property
    def sent(self) -> bool:
        return bool(self.status.get("sent_at"))


def _status_path(d: Path) -> Path:
    return d / "status.json"


def save(settings: Settings, meeting_id: str, record: MeetingRecord, b: Briefing) -> Saved:
    d = settings.briefings_dir / meeting_id
    d.mkdir(parents=True, exist_ok=True)
    subj, html, text = subject(b), to_html(b), to_text(b)
    transcript = transcript_text(record, settings)
    (d / "briefing.html").write_text(html, encoding="utf-8")
    (d / "briefing.txt").write_text(text, encoding="utf-8")
    (d / "transcript.txt").write_text(transcript, encoding="utf-8")
    (d / "briefing.json").write_text(b.to_json(), encoding="utf-8")
    status = {"subject": subj, "created_at": time.time(), "sent_at": None, "attempts": 0, "last_error": ""}
    _status_path(d).write_text(json.dumps(status), encoding="utf-8")
    return Saved(meeting_id, d, subj, html, text, transcript, status)


def load(settings: Settings, meeting_id: str) -> Saved | None:
    d = settings.briefings_dir / meeting_id
    if not _status_path(d).is_file():
        return None
    status = json.loads(_status_path(d).read_text(encoding="utf-8"))
    return Saved(meeting_id, d, status["subject"], (d / "briefing.html").read_text(encoding="utf-8"), (d / "briefing.txt").read_text(encoding="utf-8"),
                 (d / "transcript.txt").read_text(encoding="utf-8"), status)


def update_status(saved: Saved, **changes) -> None:
    saved.status.update(changes)
    _status_path(saved.dir).write_text(json.dumps(saved.status), encoding="utf-8")


def list_ids(settings: Settings) -> list[str]:
    d = settings.briefings_dir
    return sorted(p.name for p in d.iterdir() if _status_path(p).is_file()) if d.is_dir() else []


def purge_old(settings: Settings, now: float | None = None) -> list[str]:
    """Delete local briefings older than `briefing_keep_days`."""
    now = time.time() if now is None else now
    gone = []
    for i in list_ids(settings):
        status = json.loads(_status_path(settings.briefings_dir / i).read_text(encoding="utf-8"))
        if now - float(status.get("created_at", now)) > settings.briefing_keep_days * 86400:
            shutil.rmtree(settings.briefings_dir / i, ignore_errors=True)
            gone.append(i)
    return gone
