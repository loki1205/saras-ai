"""`saras eval capture <meeting>`: turn a kept meeting into a scenario draft with every name replaced.

Off unless the `eval_capture` setting is on, and it needs the meeting to have been kept (`keep_meetings`).
The draft is written to evals/captured/ with the expected action left for the owner to mark.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from ..brain.record import MeetingRecord
from ..briefing.service import find_record
from ..settings import ConfigError, Settings
from .scenario import DEFAULT_OWNER

PEOPLE = ["Bob", "Priya", "Chen", "Maria", "Tomas", "Aisha", "Jonas", "Lena", "Kofi", "Ines"]
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"https?://\S+")
_TITLE = {"mr", "ms", "mrs", "dr", "the", "and", "for", "with"}
OWNER_NAME = DEFAULT_OWNER["name"]
OWNER_SHORT = DEFAULT_OWNER["display_names"][0]


class CaptureRefused(ConfigError):
    pass


def check_allowed(settings: Settings) -> None:
    if not settings.eval_capture:
        raise CaptureRefused("Capturing meetings for evals is off. Turn on `eval_capture` in saras.toml (or on the Settings page) first; "
                             "nothing was kept or written.")
    if not settings.keep_meetings:
        raise CaptureRefused("`eval_capture` also needs `keep_meetings` on, so the meeting record is still there. Nothing was written.")


def name_parts(name: str) -> list[str]:
    return [p for p in re.split(r"[\s._-]+", name) if len(p) >= 2 and p.casefold() not in _TITLE]


class Pseudonyms:
    """Replaces every participant and owner name, in speaker labels and inside what people said."""

    def __init__(self, speakers: list[str], owner_names: list[str]):
        self.speaker_map: dict[str, str] = {}
        pairs: list[tuple[str, str]] = []
        for n in sorted({*owner_names}, key=len, reverse=True):
            pairs.append((n, OWNER_SHORT))
        free = iter(PEOPLE + [f"Person {i}" for i in range(1, 100)])
        for sp in speakers:
            if sp.casefold() in {n.casefold() for n in owner_names}:
                self.speaker_map[sp] = OWNER_SHORT
                continue
            alias = next(free)
            self.speaker_map[sp] = alias
            pairs.append((sp, alias))
            pairs += [(part, alias) for part in name_parts(sp)]
        for n in owner_names:
            pairs += [(part, OWNER_SHORT) for part in name_parts(n)]
        pairs.sort(key=lambda p: len(p[0]), reverse=True)
        self._pairs = [(re.compile(rf"(?<!\w){re.escape(a)}(?!\w)", re.I), b) for a, b in pairs]

    def text(self, s: str) -> str:
        for rx, alias in self._pairs:
            s = rx.sub(alias, s)
        return _URL.sub("https://example.com", _EMAIL.sub("someone@example.com", s))


def build_draft(record: MeetingRecord, owner_names: list[str], name: str) -> dict:
    lines = [u for u in record.transcript if not u.speaker.casefold().startswith("saras")]
    speakers = list(dict.fromkeys(u.speaker for u in lines))
    pseudo = Pseudonyms([s for s in speakers if s], owner_names)
    script, prev_end = [], 0.0
    said_at = {round(s.at, 1): s for s in record.said}
    for u in lines:
        entry = {"speaker": pseudo.speaker_map.get(u.speaker, "Someone"), "text": pseudo.text(u.text)}
        if u.language not in ("en", ""):
            entry["lang"] = u.language
        entry["after"] = round(max(0.0, u.start - prev_end), 1)
        entry["expect"] = ""  # the owner marks the expected action: silent | speak | chime_in | defer | control
        script.append(entry)
        prev_end = u.end
    people = [p for p in dict.fromkeys(e["speaker"] for e in script)]
    return {"name": name, "description": "Captured from a real meeting; names replaced. Mark `expect:` on the points that matter, "
            "fill in update and notes as they were, then move the file to evals/scenarios/.",
            "participants": people, "owner": dict(DEFAULT_OWNER), "update": "", "notes": "", "script": script,
            "_saras_did": [pseudo.text(s.text) + f" ({s.kind})" for s in said_at.values()]}


def capture(settings: Settings, ref: str, out_dir: Path = Path("evals/captured")) -> Path:
    check_allowed(settings)
    path = find_record(settings, ref)
    if path is None:
        raise ConfigError(f"No kept meeting record matches {ref!r} in {settings.meetings_dir}.")
    record = MeetingRecord.load(path)
    owner_names = sorted({settings.owner.name, *settings.owner.display_names})
    name = "captured-" + re.sub(r"[^a-z0-9]+", "-", path.stem.lower())[:40].strip("-")
    draft = build_draft(record, owner_names, name)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{name}.yml"
    target.write_text("# DRAFT: mark expect: on the points that matter, then move to evals/scenarios/.\n"
                      + yaml.safe_dump(draft, allow_unicode=True, sort_keys=False, width=100), encoding="utf-8")
    return target
