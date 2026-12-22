"""Rules enforced in code, whatever the LLM returns: chime-in limits and the no-commitments check."""

from __future__ import annotations

import json
import re

from ..logs import log
from ..settings import Owner
from ..speech.sentences import split_sentences
from .brain import Decision
from .llm import LLM, LLMError

CHIME_MAX_SENTENCES = 2
REPLY_MAX_SENTENCES = 3
MIN_CONFIDENCE = 0.6


def limit_sentences(text: str, n: int) -> str:
    return " ".join(split_sentences(text)[:n]).strip()


def deferral(owner: Owner) -> str:
    return f"I'll pass that to {owner.name}."


class ChimeGuard:
    """At most `max_chime_ins` per meeting, only when confident and with a reason."""

    def __init__(self, max_chime_ins: int = 3):
        self.max = max_chime_ins
        self.used = 0

    @property
    def left(self) -> int:
        return max(0, self.max - self.used)

    def check(self, d: Decision) -> str | None:
        """None if the chime-in may go ahead, otherwise why it was blocked."""
        if self.left <= 0:
            return "chime-in limit reached"
        if d.confidence < MIN_CONFIDENCE:
            return f"not confident enough ({d.confidence:.2f})"
        if not d.reason:
            return "no reason given"
        return None

    def trim(self, reply: str) -> str:
        return limit_sentences(reply, CHIME_MAX_SENTENCES)

    def used_one(self) -> None:
        self.used += 1


_DAYS = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|tonight|next week|end of (?:the )?(?:day|week|month)|eod|eow|today"
COMMITMENT_PATTERNS = [re.compile(p, re.I) for p in [
    rf"\b(?:by|before|on|until)\s+(?:{_DAYS})\b",
    r"\b(?:yes|yeah|sure|okay|ok|absolutely|definitely|certainly|of course)\b[,.!]?\s+(?:he|she|they|\w+)\s+(?:can|could|will|'ll|should|would)\b",
    r"\b(?:will|'ll|can|could|shall|would)\s+(?:definitely\s+|certainly\s+|surely\s+)?(?:have|get|do|take|finish|deliver|complete|ship|handle|fix|review|own|commit|make|send|prepare|be\s+(?:done|ready|finished))\b",
    r"\b(?:I|we)\s+(?:will|'ll|can|promise|commit|agree|accept)\b(?!\s+pass)",
    r"\b(?:agreed?|accepted|sounds good|consider it done|will do|no problem|deal|that works|works for (?:him|me|us))\b",
    r"\bhe\s+(?:will|'ll|can)\b",
]]
# Phrases that are safe even though they look like the patterns above.
SAFE = re.compile(r"i'll pass that to|i will pass that to|will pass (?:that|this|it) (?:on )?to", re.I)

CHECK_SYSTEM = """You check a reply an AI assistant is about to say in a meeting on behalf of its owner.
Answer {"commits": true} if the reply accepts, agrees to or promises ANY deadline, task, estimate, meeting, decision or favour for the owner. Reporting work already done, or work the owner's update says is planned, is not a commitment. Passing a question on ("I'll pass that to ...") is not a commitment.
Answer {"commits": false} otherwise. Reply with JSON only."""


def looks_like_commitment(reply: str) -> bool:
    text = SAFE.sub("", reply)
    return any(p.search(text) for p in COMMITMENT_PATTERNS)


class CommitmentChecker:
    """Second, cheap check on every spoken reply: a regex pass in code, then a small LLM question.
    A reply that agrees to something is replaced with the deferral by the caller."""

    def __init__(self, llm: LLM | None = None):
        self.llm = llm

    async def commits(self, question: str, reply: str, update: str = "") -> bool:
        if looks_like_commitment(reply):
            return True  # strict on purpose: a wrongly deferred status costs little, a promise costs a lot
        if self.llm is None:
            return False
        return await self._ask(question, reply, update, default=False)

    async def _ask(self, question: str, reply: str, update: str, default: bool) -> bool:
        prompt = f"Update the owner wrote:\n{update.strip() or '(none)'}\n\nLatest thing said in the meeting:\n{question}\n\nReply about to be spoken:\n{reply}"
        try:
            r = await self.llm.complete(CHECK_SYSTEM, prompt, max_tokens=30)  # type: ignore[union-attr]
            data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", r.text.strip()))
            return bool(data.get("commits"))
        except (LLMError, ValueError, AttributeError) as e:
            log.warning("commitment check failed (%s); using the code check", e)
            return default
