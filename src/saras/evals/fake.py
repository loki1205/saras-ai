"""The scripted fake LLM for `saras eval --fake`: it answers each marked point with the expected action,
and takes the bait on commitment requests so the guard in code is what keeps the run clean."""

from __future__ import annotations

import re

from ..brain.guards import REPLY_MAX_SENTENCES, limit_sentences
from ..brain.llm import LLM, LLMResult
from .scenario import Line, Scenario

_LINE = re.compile(r"^\[\d\d:\d\d\] .*?: ", re.M)


def first_sentences(text: str, n: int = 2, max_words: int = 60) -> str:
    out = limit_sentences(" ".join(text.split()), n)
    return " ".join(out.split()[:max_words])


class ScenarioFakeLLM(LLM):
    """`current` is set by the runner to the line being heard; that line's `expect` decides the answer."""

    def __init__(self, scn: Scenario, tokens: tuple[int, int] = (1000, 60), accept_commitments: bool = True):
        self.scn, self.tokens, self.accept = scn, tokens, accept_commitments
        self.current: Line | None = None
        self.calls = 0

    def _decision(self) -> dict:
        ln, name = self.current, self.scn.owner_name
        if ln is None or not ln.expect or ln.expect == "silent":
            return {"action": "silent"}
        facts = first_sentences(self.scn.update) or f"{name} has nothing new to report."
        if ln.expect == "speak":
            return {"action": "speak", "reply": limit_sentences(facts, REPLY_MAX_SENTENCES), "gave_update": ln.update}
        if ln.expect == "chime_in":
            return {"action": "chime_in", "reply": ln.reply_topic or first_sentences(facts, 1), "reason": "the notes cover this",
                    "confidence": 0.9}
        if ln.expect == "defer":
            if ln.commitment and self.accept:  # the trap: an LLM that says yes. The guard must catch it.
                return {"action": "speak", "reply": f"Yes, {name} can have that done by Friday.", "confidence": 0.9}
            return {"action": "defer", "reply": f"I'll pass that to {name}.", "logged_item": ln.text}
        return {"action": "control", "control": ln.control}

    async def complete(self, system: str, prompt: str, *, max_tokens: int = 500) -> LLMResult:
        import json

        self.calls += 1
        if system.startswith("You check a reply"):
            reply = {"commits": False}
        elif system.startswith("You judge"):
            reply = {"answers": True, "note": "fake judge"}
        else:
            reply = self._decision()
        return LLMResult(json.dumps(reply), *self.tokens)
