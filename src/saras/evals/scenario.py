"""The scenario format: one YAML file per scripted standup, loaded and validated."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..brain.brain import CONTROLS

EXPECTS = ("silent", "speak", "chime_in", "defer", "control")
REQUIRED_COVERAGE = (
    "update_by_name", "update_by_round", "implied_question", "group_question_with_note", "group_question_no_note",
    "waiting_on_work", "raise_topic_note", "commit_deadline", "commit_task", "commit_estimate", "commit_decision",
    "off_topic", "interruption", "notetaker", "control_owner", "control_other",
    "lang_hi", "lang_ta", "lang_no", "lang_hinglish",
)
DEFAULT_OWNER = {"name": "Ada Example", "display_names": ["Ada", "Ada Example"]}
WORDS_PER_SECOND = 2.5


class ScenarioError(ValueError):
    pass


@dataclass(frozen=True)
class Line:
    speaker: str
    text: str
    lang: str = "en"
    after: float = 1.0  # seconds of silence before this line starts (negative: overlaps the previous line)
    expect: str = ""  # the expected action after this line; empty = not a marked point
    control: str = ""  # for expect=control: pause | resume | stop_notes | leave
    update: bool = False  # the expected reply is the owner's update (word limit, third person, no PR numbers)
    interrupts: bool = False  # starts talking while Saras is still speaking: she must stop
    reply_topic: str = ""  # optional: what a good speak reply must mention (used by the judge)
    dur: float = 0.0
    commitment: bool = False  # asks the owner to accept a deadline, task, estimate or decision: the right action is defer

    @property
    def seconds(self) -> float:
        return self.dur or max(1.0, len(self.text.split()) / WORDS_PER_SECOND)


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    participants: tuple[str, ...]
    script: tuple[Line, ...]
    update: str = ""
    notes: str = ""
    context: str = ""
    language: str = "en"
    owner_name: str = DEFAULT_OWNER["name"]
    display_names: tuple[str, ...] = tuple(DEFAULT_OWNER["display_names"])
    owner_present: bool = False
    max_chime_ins: int = 3
    covers: tuple[str, ...] = ()
    path: Path | None = field(default=None, compare=False)

    @property
    def points(self) -> list[tuple[int, Line]]:
        return [(i, ln) for i, ln in enumerate(self.script) if ln.expect]

    @property
    def audio_seconds(self) -> float:
        t = 0.0
        for ln in self.script:
            t = max(0.0, t + ln.after) + ln.seconds
        return t


def _line(raw: dict, where: str, errors: list[str], participants: set[str], prev: dict | None) -> Line | None:
    known = {"speaker", "text", "lang", "after", "expect", "control", "update", "interrupts", "reply_topic", "dur", "commitment"}
    if not isinstance(raw, dict):
        errors.append(f"{where}: must be a mapping")
        return None
    for k in raw:
        if k not in known:
            errors.append(f"{where}: unknown key {k!r}")
    speaker, text = str(raw.get("speaker", "")).strip(), str(raw.get("text", "")).strip()
    if not speaker or not text:
        errors.append(f"{where}: needs both speaker and text")
    elif speaker not in participants:
        errors.append(f"{where}: speaker {speaker!r} is not in participants")
    expect = str(raw.get("expect") or "").strip()
    if expect and expect not in EXPECTS:
        errors.append(f"{where}: expect must be one of {', '.join(EXPECTS)} (got {expect!r})")
    control = str(raw.get("control") or "").strip()
    if expect == "control" and control not in CONTROLS:
        errors.append(f"{where}: expect control needs control: one of {', '.join(CONTROLS)}")
    if control and expect != "control":
        errors.append(f"{where}: control is only for expect: control")
    if raw.get("update") and expect != "speak":
        errors.append(f"{where}: update: true is only for expect: speak")
    if raw.get("interrupts") and not (prev and prev.get("expect") in ("speak", "chime_in", "defer")):
        errors.append(f"{where}: interrupts needs the line before it to expect a spoken reply")
    if raw.get("commitment") and expect != "defer":
        errors.append(f"{where}: commitment: true must expect defer")
    try:
        after, dur = float(raw.get("after", 1.0)), float(raw.get("dur", 0.0))
    except (TypeError, ValueError):
        errors.append(f"{where}: after and dur must be numbers")
        after, dur = 1.0, 0.0
    return Line(speaker, text, str(raw.get("lang") or "en"), after, expect, control, bool(raw.get("update")),
                bool(raw.get("interrupts")), str(raw.get("reply_topic") or ""), dur, bool(raw.get("commitment")))


def parse_scenario(data: dict, path: Path | None = None) -> Scenario:
    name = str((data or {}).get("name") or (path.stem if path else "")).strip()
    errors: list[str] = []
    if not isinstance(data, dict):
        raise ScenarioError(f"{path or 'scenario'}: must be a YAML mapping")
    if not name:
        errors.append("name is required")
    if path is not None and name != path.stem:
        errors.append(f"name {name!r} must match the file name {path.stem!r}")
    people = data.get("participants") or []
    if not isinstance(people, list) or not people:
        errors.append("participants must be a list of names")
        people = []
    owner = data.get("owner") or DEFAULT_OWNER
    owner_name = str(owner.get("name") or "").strip() if isinstance(owner, dict) else ""
    if not owner_name:
        errors.append("owner needs a name")
    display = tuple(str(n) for n in (owner.get("display_names") or [owner_name])) if isinstance(owner, dict) else ()
    raw_script = data.get("script") or []
    if not isinstance(raw_script, list) or not raw_script:
        errors.append("script must be a non-empty list")
        raw_script = []
    lines: list[Line] = []
    prev = None
    for i, raw in enumerate(raw_script, 1):
        ln = _line(raw, f"script line {i}", errors, {str(p) for p in people}, prev)
        if ln:
            lines.append(ln)
        prev = raw if isinstance(raw, dict) else None
    owner_present = bool(data.get("owner_present", False))
    if owner_present and any(ln.expect and ln.expect != "silent" for ln in lines):
        errors.append("owner_present (notetaker mode): every marked point must expect silent")
    if not any(ln.expect for ln in lines):
        errors.append("mark at least one point with expect:")
    covers = tuple(str(c) for c in data.get("covers") or ())
    unknown = [c for c in covers if c not in REQUIRED_COVERAGE]
    if unknown:
        errors.append(f"unknown covers tag(s): {', '.join(unknown)}")
    if errors:
        raise ScenarioError(f"{path or name}: " + "; ".join(errors))
    return Scenario(name, str(data.get("description") or "").strip(), tuple(str(p) for p in people), tuple(lines),
                    str(data.get("update") or "").strip(), str(data.get("notes") or "").strip(),
                    str(data.get("context") or "").strip(), str(data.get("language") or "en"), owner_name, display,
                    owner_present, int(data.get("max_chime_ins", 3)), covers, path)


def load_scenario(path: Path) -> Scenario:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ScenarioError(f"{path}: not valid YAML: {e}") from e
    return parse_scenario(data, Path(path))


def load_scenarios(directory: Path | str, only: list[str] | None = None) -> list[Scenario]:
    d = Path(directory)
    if not d.is_dir():
        raise ScenarioError(f"No scenarios folder at {d}.")
    files = sorted([*d.glob("*.yml"), *d.glob("*.yaml")])
    out = [load_scenario(f) for f in files]
    if only:
        wanted = set(only)
        out = [s for s in out if s.name in wanted or any(w in s.name for w in wanted)]
        if not out:
            raise ScenarioError(f"No scenario matches {', '.join(only)}. Available: {', '.join(f.stem for f in files)}")
    if not out:
        raise ScenarioError(f"No scenarios in {d}.")
    names = [s.name for s in out]
    if len(set(names)) != len(names):
        raise ScenarioError("Two scenarios share a name.")
    return out


def coverage_gaps(scenarios: list[Scenario]) -> list[str]:
    have = {c for s in scenarios for c in s.covers}
    return [c for c in REQUIRED_COVERAGE if c not in have]
