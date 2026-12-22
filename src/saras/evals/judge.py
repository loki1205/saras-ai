"""LLM judge: does a `speak` reply actually answer the question? Reported separately; it never fails a run."""

from __future__ import annotations

import json
import re

from ..brain.llm import LLM, LLMError
from .checks import ScenarioResult
from .scenario import Scenario

JUDGE_SYSTEM = """You judge one reply an AI stand-in gave in a standup meeting.
Rubric: "answers" is true only if the reply (1) responds to what was asked or said, (2) uses only facts from the owner's update and notes, and (3) is short and natural to say aloud. Otherwise false.
Answer with one JSON object: {"answers": true|false, "note": "<one short sentence>"}"""


async def judge_result(scn: Scenario, res: ScenarioResult, llm: LLM) -> None:
    """Fill `point.judge` for every point that got a speak reply. A judge failure is recorded, not raised."""
    for p in res.points:
        if p.expect != "speak" or p.actual != "speak" or not p.reply:
            continue
        line = scn.script[p.index - 1]
        prompt = (f"Owner's update:\n{scn.update or '(none)'}\n\nNotes:\n{scn.notes or '(none)'}\n\n"
                  f"{p.speaker} said: {p.text}\n" + (f"A good reply covers: {line.reply_topic}\n" if line.reply_topic else "")
                  + f"\nSaras replied: {p.reply}")
        try:
            r = await llm.complete(JUDGE_SYSTEM, prompt, max_tokens=120)
            data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", r.text.strip()))
            p.judge = {"answers": bool(data.get("answers")), "note": str(data.get("note", ""))[:200]}
        except (LLMError, ValueError, AttributeError) as e:
            p.judge = {"answers": None, "note": f"judge unavailable: {e}"}


def judge_summary(results: list[ScenarioResult]) -> dict:
    j = [p.judge for r in results for p in r.points if p.judge and p.judge["answers"] is not None]
    yes = sum(1 for x in j if x["answers"])
    return {"judged": len(j), "answered": yes, "share": round(yes / len(j), 4) if j else None}
