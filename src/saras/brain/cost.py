"""Token and cost tracking with the per-meeting cap."""

from __future__ import annotations

from ..logs import log
from .llm import LLM, LLMResult


class CostTracker:
    def __init__(self, cap_usd: float = 0.50, input_usd_per_mtok: float = 0.30, output_usd_per_mtok: float = 2.50):
        self.cap_usd, self.in_price, self.out_price = cap_usd, input_usd_per_mtok, output_usd_per_mtok
        self.input_tokens = self.output_tokens = self.requests = 0
        self.usd = 0.0

    def add(self, r: LLMResult) -> float:
        cost = (r.input_tokens * self.in_price + r.output_tokens * self.out_price) / 1_000_000
        self.input_tokens += r.input_tokens
        self.output_tokens += r.output_tokens
        self.requests += 1
        self.usd += cost
        log.info("llm request %d: %d in, %d out tokens, ~$%.5f (meeting total ~$%.4f of $%.2f)",
                 self.requests, r.input_tokens, r.output_tokens, cost, self.usd, self.cap_usd)
        return cost

    @property
    def capped(self) -> bool:
        return self.usd >= self.cap_usd

    def summary(self) -> dict:
        return {"requests": self.requests, "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens, "usd": round(self.usd, 6), "cap_usd": self.cap_usd}


class MeteredLLM(LLM):
    """Wraps any LLM so every request is counted."""

    def __init__(self, inner: LLM, tracker: CostTracker):
        self.inner, self.tracker = inner, tracker

    async def complete(self, system: str, prompt: str, *, max_tokens: int = 500) -> LLMResult:
        r = await self.inner.complete(system, prompt, max_tokens=max_tokens)
        self.tracker.add(r)
        return r

    async def close(self) -> None:
        await self.inner.close()
