"""Fakes for Story 6: a clock you advance by hand."""

import asyncio

BASE = 1_800_000_000.0  # an arbitrary "now"


class FakeClock:
    def __init__(self, now: float = BASE):
        self.t = now
        self._sleepers: list[tuple[float, asyncio.Future]] = []

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        fut = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.t + seconds, fut))
        await fut

    def advance(self, seconds: float) -> None:
        self.t += seconds
        for item in list(self._sleepers):
            if item[0] <= self.t:
                self._sleepers.remove(item)
                if not item[1].done():
                    item[1].set_result(None)
