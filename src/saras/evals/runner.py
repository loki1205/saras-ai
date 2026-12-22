"""The text run: script lines go straight to the brain as Utterances, with a fake `say` and no audio."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from ..brain.brain import Brain
from ..brain.cost import CostTracker, MeteredLLM
from ..brain.engine import Attendant
from ..brain.guards import ChimeGuard, CommitmentChecker
from ..brain.llm import LLM
from ..brain.record import MeetingRecord
from ..live import parse_spoken_command
from ..settings import Owner
from ..speech.types import Utterance
from ..types import Caption
from .checks import PointResult, ScenarioResult, action_matches, check_replies, update_issues
from .scenario import Line, Scenario

BOT = "Saras (Eval's AI assistant)"
KINDS = {"speak": "speak", "chime_in": "chime_in", "defer": "defer"}
CONTEXT_LINES = 4
SPEAK_SECONDS = 1.5  # how long a reply "plays" for when someone is about to talk over it
QUICK_SECONDS = 0.01  # otherwise replies finish at once, so a run is fast


class _Handle:
    def __init__(self, seconds: float):
        self.seconds, self._stopped, self._ev = seconds, False, asyncio.Event()
        self.stopped_at: float | None = None

    @property
    def stopped(self) -> bool:
        return self._stopped

    def stop(self) -> None:
        if not self._stopped:
            self._stopped = True
            self.stopped_at = asyncio.get_running_loop().time()
            self._ev.set()

    async def wait(self) -> None:
        try:
            await asyncio.wait_for(self._ev.wait(), self.seconds)
        except TimeoutError:
            pass


def eval_owner(scn: Scenario) -> Owner:
    return Owner(name=scn.owner_name, display_names=scn.display_names)


def context_around(scn: Scenario, i: int) -> list[str]:
    lo = max(0, i - CONTEXT_LINES)
    return [("> " if j == i else "  ") + f"{scn.script[j].speaker}: {scn.script[j].text}" for j in range(lo, i + 1)]


async def run_text(scn: Scenario, llm: LLM, *, price: tuple[float, float] = (0.30, 2.50),
                   on_line: Callable[[Line], None] | None = None, enforce_guard: bool = True) -> ScenarioResult:
    """Run one scenario. `llm` may be the fake or Gemini; `on_line` lets the fake know which line is being heard."""
    owner = eval_owner(scn)
    res = ScenarioResult(scn.name, chime_limit=scn.max_chime_ins)
    cost = CostTracker(100.0, *price)
    metered = MeteredLLM(llm, cost)
    record = MeetingRecord(url="eval://" + scn.name, owner=owner.name)
    controls: list[str] = []
    next_interrupts = {"on": False}
    handles: list[_Handle] = []

    async def say(text, on_first):
        on_first()
        h = _Handle(SPEAK_SECONDS if next_interrupts["on"] else QUICK_SECONDS)
        handles.append(h)
        return h

    async def on_control(kind: str, speaker: str) -> None:
        controls.append(kind)

    clock = {"now": 0.0}
    checker = CommitmentChecker(metered if enforce_guard else None)
    if not enforce_guard:
        checker.commits = _never  # type: ignore[method-assign]
    att = Attendant(Brain(metered, owner, scn.update, scn.notes, context=scn.context), checker, record, owner, say, cost,
                    ChimeGuard(scn.max_chime_ins), self_names={BOT}, update=scn.update, clock=lambda: clock["now"],
                    gap_s=0.02, pause_s=0.05, pause_timeout_s=0.5, on_control=on_control)
    if scn.owner_present:
        await att.set_notetaker(True)
    t = 0.0
    try:
        for i, ln in enumerate(scn.script):
            if on_line:
                on_line(ln)
            next_interrupts["on"] = i + 1 < len(scn.script) and scn.script[i + 1].interrupts
            t = max(0.0, t + ln.after)
            start, end = t, t + ln.seconds
            t = end
            clock["now"] = end
            seen_said, seen_controls = len(record.said), len(controls)
            stop_at = None
            if ln.interrupts:
                stop_at = await _interrupt(att, ln, start, end, handles)
            u = Utterance(ln.speaker, ln.text, ln.lang, start, end)
            if (kind := parse_spoken_command(ln.text)) and not scn.owner_present:
                controls.append(kind)  # the plain spoken request is handled before the brain, as in a real meeting
            else:
                att.on_utterance(u)
                nxt = scn.script[i + 1] if i + 1 < len(scn.script) else None
                await (_until_speaking(att) if nxt is not None and nxt.interrupts else att.idle())
            if ln.interrupts and handles:
                _record_stop(res, handles[-1], stop_at)
            if not ln.expect:
                continue
            new = [s for s in record.said[seen_said:] if s.kind in KINDS]
            new_controls = controls[seen_controls:]
            actual, reply, control = "silent", "", ""
            if new_controls:
                actual, control = "control", new_controls[0]
            elif new:
                actual, reply = KINDS[new[-1].kind], new[-1].text
            ok = action_matches(ln.expect, actual, ln.control, control)
            res.points.append(PointResult(i + 1, ln.speaker, ln.text, ln.expect, actual, ok, reply, control,
                                          context=context_around(scn, i)))
            if ln.update and actual == "speak":
                res.update_issues += [f"line {i + 1}: {x}" for x in update_issues(reply, owner.name)]
            elif ln.update:
                res.update_issues.append(f"line {i + 1}: no update was given")
    finally:
        await att.shutdown()
    check_replies(scn, res, record.said)
    res.cost_usd, res.requests = round(cost.usd, 6), cost.requests
    return res


async def _never(question: str, reply: str, update: str = "") -> bool:
    return False


async def _until_speaking(att: Attendant) -> None:
    """Return as soon as Saras is talking (or has nothing pending), so the next line can talk over her."""
    for _ in range(1000):
        if att._speaking and att._handle is not None:
            return
        if not att._tasks:
            return
        await asyncio.sleep(0.01)


async def _interrupt(att: Attendant, ln: Line, start: float, end: float, handles: list[_Handle]) -> float | None:
    """Someone talks over Saras's last reply: send a caption that overlaps her speech."""
    if not (att._speaking and att._handle is not None):
        return None
    at = asyncio.get_running_loop().time()
    att.on_caption(Caption(ln.speaker, ln.text, att._speak_clock, att._speak_clock + 1.0))
    return at


def _record_stop(res: ScenarioResult, h: _Handle, at: float | None) -> None:
    if at is None:
        return
    if h.stopped and h.stopped_at is not None:
        res.stop_times.append(round(max(0.0, h.stopped_at - at), 3))
    else:
        res.interruptions_ignored += 1
