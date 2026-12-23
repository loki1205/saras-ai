"""MeetingRecord: everything that happened, saved as JSON for the briefing (Story 5)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from ..speech.types import Utterance


@dataclass
class Said:
    text: str
    kind: str  # "introduction" | "speak" | "chime_in" | "defer" | "acknowledge"
    reason: str = ""
    at: float = 0.0  # recording seconds when Saras started
    interrupted: bool = False
    latency_s: float | None = None  # question ended -> Saras started speaking


@dataclass
class Deferred:
    item: str  # the question or request, as logged
    speaker: str = ""
    kind: str = "question"  # "question" | "commitment_request"


@dataclass
class MeetingRecord:
    url: str = ""
    title: str = ""  # meeting title when known; the briefing falls back to the link
    owner: str = ""
    started_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))
    ended_at: str = ""
    end_reason: str = ""
    transcript: list[Utterance] = field(default_factory=list)
    said: list[Said] = field(default_factory=list)
    deferred: list[Deferred] = field(default_factory=list)
    requests: list[Deferred] = field(default_factory=list)  # asks for a deadline, task or decision
    interruptions: int = 0
    cost: dict = field(default_factory=dict)
    cost_cap_reached: bool = False
    pauses: list[dict] = field(default_factory=list)  # {"start": s, "end": s | None}: recording seconds while Saras was paused
    notes_stopped_at: float | None = None  # recording seconds when the owner (or someone) stopped the notes
    control_log: list[str] = field(default_factory=list)  # who asked Saras to stop notes or leave, in plain words
    presence: list[dict] = field(default_factory=list)  # {"at": recording seconds, "owner_present": bool}: when the owner came or left

    def add_utterance(self, u: Utterance) -> None:
        self.transcript.append(u)

    def window(self, n: int = 40) -> str:
        """The last n transcript lines as `[mm:ss] Speaker (lang): words`."""
        lines = []
        for u in self.transcript[-n:]:
            m, s = divmod(int(u.start), 60)
            lang = "" if u.language in ("en", "") else f" ({u.language})"
            lines.append(f"[{m:02d}:{s:02d}] {u.speaker}{lang}: {u.text}")
        return "\n".join(lines)

    def recent_said(self, n: int = 5) -> list[str]:
        return [s.text for s in self.said[-n:]]

    def finish(self, reason: str) -> None:
        self.ended_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self.end_reason = reason

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", self.url.lower().split("//")[-1]).strip("-")[:40] or "meeting"
        stamp = datetime.fromisoformat(self.started_at).strftime("%Y%m%d-%H%M%S")
        path = directory / f"{stamp}-{slug}.json"
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    @classmethod
    def from_dict(cls, d: dict) -> MeetingRecord:
        known = {f for f in cls.__dataclass_fields__}
        r = cls(**{k: v for k, v in d.items() if k in known and k not in ("transcript", "said", "deferred", "requests")})
        r.transcript = [Utterance(**u) for u in d.get("transcript", [])]
        r.said = [Said(**x) for x in d.get("said", [])]
        r.deferred = [Deferred(**x) for x in d.get("deferred", [])]
        r.requests = [Deferred(**x) for x in d.get("requests", [])]
        return r

    @classmethod
    def load(cls, path: Path) -> MeetingRecord:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
