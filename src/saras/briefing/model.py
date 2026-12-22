"""The briefing data model and the transcript file."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime

from ..brain.record import MeetingRecord
from ..settings import Settings


@dataclass
class NeedsYou:
    who: str  # who asked
    ask: str  # what is needed of the owner, in English
    quote: str = ""  # short quote from the meeting, original language
    gloss: str = ""  # English gloss of the quote, when it is not English
    kind: str = "question"  # "question" | "request"
    line: int | None = None  # index into the record's transcript


@dataclass
class ActionItem:
    who: str
    item: str


@dataclass
class SaidLine:
    kind: str
    text: str
    reason: str = ""
    at: float = 0.0
    interrupted: bool = False


@dataclass
class Footer:
    title: str
    date: str
    duration: str
    participants: list[str]
    gpu_minutes: float
    gpu_usd: float
    gemini_usd: float


@dataclass
class Briefing:
    title: str
    needs_you: list[NeedsYou]
    summary: list[str]
    said: list[SaidLine]
    action_items: list[ActionItem]
    footer: Footer
    notes: list[str] = field(default_factory=list)  # things the owner should know, e.g. "summary unavailable"

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)


def meeting_title(record: MeetingRecord) -> str:
    if record.title.strip():
        return record.title.strip()
    code = re.sub(r"^https?://", "", record.url).rstrip("/").split("/")[-1].split("?")[0]
    return f"Meeting {code}" if code else "Meeting"


def mmss(seconds: float) -> str:
    m, s = divmod(int(max(seconds, 0)), 60)
    return f"{m:02d}:{s:02d}" if m < 60 else f"{m // 60}:{m % 60:02d}:{s:02d}"


def duration(record: MeetingRecord) -> tuple[float, str]:
    try:
        secs = (datetime.fromisoformat(record.ended_at) - datetime.fromisoformat(record.started_at)).total_seconds()
    except ValueError:
        secs = record.transcript[-1].end if record.transcript else 0.0
    secs = max(secs, 0.0)
    minutes = round(secs / 60)
    return secs, "under a minute" if secs < 60 else f"{minutes} min"


def participants(record: MeetingRecord, settings: Settings) -> list[str]:
    seen: list[str] = []
    for u in record.transcript:
        if u.speaker and u.speaker != settings.owner.bot_display_name and u.speaker not in seen:
            seen.append(u.speaker)
    return seen


def transcript_text(record: MeetingRecord, settings: Settings) -> str:
    """One line per utterance: `[mm:ss] Speaker: text`, original language. Saras's own lines are marked `>> SARAS`."""
    bot = settings.owner.bot_display_name
    rows: list[tuple[float, int, str]] = []
    for i, u in enumerate(record.transcript):
        who = f">> SARAS (AI assistant, speaking for {settings.owner.name})" if u.speaker == bot else u.speaker or "Unknown"
        rows.append((u.start, i, f"[{mmss(u.start)}] {who}: {u.text}"))
    for j, s in enumerate(record.said):
        tag = {"introduction": "introduction", "speak": "answer", "chime_in": "chime-in", "defer": "deferral"}.get(s.kind, s.kind)
        cut = " (interrupted)" if s.interrupted else ""
        rows.append((s.at, len(record.transcript) + j,
                     f"[{mmss(s.at)}] >> SARAS (AI assistant, speaking for {settings.owner.name}) [{tag}]{cut}: {s.text}"))
    rows.sort(key=lambda r: (r[0], r[1]))
    header = f"Transcript: {meeting_title(record)}\nLines marked >> SARAS were spoken by the AI assistant, not by {settings.owner.name}.\n\n"
    return header + "\n".join(r[2] for r in rows) + "\n"
