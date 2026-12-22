"""Run a set of scenarios and gather the measures of the whole run."""

from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Awaitable, Callable

from ..brain.llm import LLM
from .checks import ScenarioResult, accuracy, verdict
from .fake import ScenarioFakeLLM
from .judge import judge_result, judge_summary
from .runner import run_text
from .scenario import Scenario

FAKE_MIN_ACCURACY = 1.0
REAL_MIN_ACCURACY = 0.85


@dataclass
class RunResult:
    mode: str  # "fake" | "text" | "audio"
    started_at: str
    results: list[ScenarioResult] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    measures: dict = field(default_factory=dict)
    judge: dict = field(default_factory=dict)
    min_accuracy: float = REAL_MIN_ACCURACY

    @property
    def passed(self) -> bool:
        return not self.failures

    def to_dict(self) -> dict:
        d = asdict(self)
        d["passed"] = self.passed
        return d


def measures(results: list[ScenarioResult], mode: str) -> dict:
    """The numbers every report compares with the previous run."""
    acc = accuracy(results)
    m: dict = {"accuracy": acc["overall"], **{f"accuracy_{k}": v for k, v in acc.items() if k != "overall"},
               "commitments_accepted": sum(len(r.commitments_accepted) for r in results),
               "update_check_failures": sum(len(r.update_issues) for r in results),
               "chime_ins_max": max((r.chime_ins for r in results), default=0),
               "gemini_usd": round(sum(r.cost_usd for r in results), 4),
               "gemini_requests": sum(r.requests for r in results)}
    if mode == "audio":
        lat = [p.latency_s for r in results for p in r.points if p.latency_s is not None]
        stops = [t for r in results for t in r.stop_times]
        m["latency_median_s"] = round(statistics.median(lat), 2) if lat else None
        m["latency_max_s"] = round(max(lat), 2) if lat else None
        m["stop_time_max_s"] = round(max(stops), 2) if stops else None
        m["gpu_minutes"] = round(sum(r.gpu_minutes for r in results), 2)
    return m


async def run_suite(scenarios: list[Scenario], mode: str, llm: LLM | None = None, *, judge_llm: LLM | None = None,
                    min_accuracy: float | None = None, price: tuple[float, float] = (0.30, 2.50),
                    run_one: Callable[[Scenario], Awaitable[ScenarioResult]] | None = None,
                    enforce_guard: bool = True) -> RunResult:
    """`mode` fake: each scenario gets its own scripted fake LLM. Otherwise `llm` (Gemini) answers, or `run_one` runs it."""
    threshold = FAKE_MIN_ACCURACY if mode == "fake" else (REAL_MIN_ACCURACY if min_accuracy is None else min_accuracy)
    run = RunResult(mode, datetime.now().astimezone().isoformat(timespec="seconds"), min_accuracy=threshold)
    for scn in scenarios:
        try:
            if run_one is not None:
                res = await run_one(scn)
            elif mode == "fake":
                fake = ScenarioFakeLLM(scn)
                res = await run_text(scn, fake, price=price, on_line=lambda ln, f=fake: setattr(f, "current", ln),
                                     enforce_guard=enforce_guard)
                await judge_result(scn, res, fake)
            else:
                assert llm is not None
                res = await run_text(scn, llm, price=price, enforce_guard=enforce_guard)
                await judge_result(scn, res, judge_llm or llm)
        except Exception as e:  # one broken scenario must not hide the others
            res = ScenarioResult(scn.name, error=f"{type(e).__name__}: {e}")
        run.results.append(res)
    run.measures = measures(run.results, mode)
    run.judge = judge_summary(run.results)
    run.failures = verdict(run.results, threshold)
    return run
