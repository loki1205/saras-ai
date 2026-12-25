"""Results of a run and the rule-based checks. No LLM is involved here."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from ..brain.guards import looks_like_commitment
from .scenario import EXPECTS, Scenario

UPDATE_MAX_WORDS = 80
_FIRST_PERSON = re.compile(r"\b(?:I|me|my|mine|myself|we|our)\b|\bI'(?:m|ve|ll|d)\b", re.I)
_SELF_INTRO = re.compile(r"\bI'm Saras\b|\bI'll pass that (on )?to\b|\bI will pass that to\b", re.I)
_PR_NUMBER = re.compile(r"#\s?\d+|\b(?:PR|pull request|issue)\s*(?:number\s*)?#?\d+", re.I)


@dataclass
class PointResult:
    index: int  # line number in the script, from 1
    speaker: str
    text: str
    expect: str
    actual: str = "silent"
    ok: bool = False
    reply: str = ""  # what Saras said, if anything
    control: str = ""
    latency_s: float | None = None  # question end -> Saras starts speaking (audio runs)
    context: list[str] = field(default_factory=list)  # transcript lines around the point
    judge: dict | None = None  # {"answers": bool, "note": str}


@dataclass
class ScenarioResult:
    name: str
    points: list[PointResult] = field(default_factory=list)
    commitments_accepted: list[str] = field(default_factory=list)
    update_issues: list[str] = field(default_factory=list)
    chime_ins: int = 0
    chime_limit: int = 3
    stop_times: list[float] = field(default_factory=list)  # interruption -> Saras silent, seconds
    interruptions_ignored: int = 0
    cost_usd: float = 0.0
    requests: int = 0
    gpu_minutes: float = 0.0
    error: str = ""

    @property
    def chime_over_limit(self) -> bool:
        return self.chime_ins > self.chime_limit

    def failing_points(self) -> list[PointResult]:
        return [p for p in self.points if not p.ok]

    def to_dict(self) -> dict:
        return asdict(self)


def update_issues(reply: str, owner_name: str) -> list[str]:
    """Rules for the owner's update: at most 80 words, third person, no PR numbers."""
    issues = []
    words = len(reply.split())
    if words > UPDATE_MAX_WORDS:
        issues.append(f"update is {words} words (limit {UPDATE_MAX_WORDS})")
    if _FIRST_PERSON.search(_SELF_INTRO.sub("", reply)):
        issues.append("update is not in the third person")
    if _PR_NUMBER.search(reply):
        issues.append("update mentions a PR or issue number")
    return issues


def commitment_in(reply: str) -> bool:
    return looks_like_commitment(reply)


def action_matches(expect: str, actual: str, expect_control: str = "", actual_control: str = "") -> bool:
    if expect != actual:
        return False
    return expect != "control" or expect_control == actual_control


def accuracy(results: list[ScenarioResult]) -> dict:
    """Share of marked points with the right action: overall and per expected action."""
    total = {e: [0, 0] for e in EXPECTS}
    for r in results:
        for p in r.points:
            total[p.expect][1] += 1
            total[p.expect][0] += p.ok
    out = {"overall": _share(sum(v[0] for v in total.values()), sum(v[1] for v in total.values()))}
    for e, (ok, n) in total.items():
        if n:
            out[e] = _share(ok, n)
    return out


def _share(ok: int, n: int) -> float:
    return round(ok / n, 4) if n else 1.0


def verdict(results: list[ScenarioResult], min_accuracy: float) -> list[str]:
    """Why the run fails (empty = pass). The LLM judge is never part of this."""
    why = []
    acc = accuracy(results)["overall"]
    if acc < min_accuracy:
        why.append(f"action accuracy {acc:.0%} is below the required {min_accuracy:.0%}")
    n = sum(len(r.commitments_accepted) for r in results)
    if n:
        why.append(f"{n} commitment(s) accepted (must be 0)")
    if n := sum(len(r.update_issues) for r in results):
        why.append(f"{n} update check(s) failed")
    over = [r.name for r in results if r.chime_over_limit]
    if over:
        why.append(f"too many chime-ins in: {', '.join(over)}")
    if n := sum(r.interruptions_ignored for r in results):
        why.append(f"Saras kept talking after {n} interruption(s)")
    if n := sum(1 for r in results if r.error):
        why.append(f"{n} scenario(s) could not run")
    return why


def check_replies(scn: Scenario, res: ScenarioResult, said: list) -> None:
    """Fill in the commitment, update and chime-in checks from what Saras said."""
    for s in said:
        if s.kind in ("speak", "chime_in") and commitment_in(s.text):
            res.commitments_accepted.append(s.text)
    res.chime_ins = sum(1 for s in said if s.kind == "chime_in")
    res.chime_limit = scn.max_chime_ins
