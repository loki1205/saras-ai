"""A call session: join, announce, log, and leave by the rules.

Saras leaves when the meeting ends, when it is the only participant left,
on request (`saras leave`), or after the maximum meeting time.
"""

from __future__ import annotations

import asyncio

from .adapter import MeetingAdapter, PcmSource, SilencedSpeech, SpeechHandle
from .logs import log
from .settings import Settings
from .types import Caption, JoinMode, Status


class CallSession:
    def __init__(self, adapter: MeetingAdapter, settings: Settings, on_caption=None, announce: bool = True):
        self.adapter, self.settings = adapter, settings
        self.announce = announce  # False when the caller posts the first chat line itself (notetaker or stand-in)
        self.on_caption = on_caption
        self.joined = asyncio.Event()
        self.closed = asyncio.Event()
        self.end_reason = ""
        self.failure = ""
        self._tasks: list[asyncio.Task] = []
        self._closing = False

    async def start(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> None:
        # subscribe before joining so nothing is missed
        statuses = self.adapter.status_events()
        captions = self.adapter.captions()
        await self.adapter.join(url, mode)
        self._tasks = [
            asyncio.create_task(self._watch_status(statuses)),
            asyncio.create_task(self._watch_captions(captions)),
            asyncio.create_task(self._watch_alone()),
            asyncio.create_task(self._watch_time_limit()),
        ]

    async def _watch_status(self, statuses) -> None:
        async for ev in statuses:
            if ev.status is Status.JOINED and not self.joined.is_set():
                self.joined.set()
                if self.announce:
                    await self.chat(self.settings.owner.announcement)
            elif ev.status is Status.ENDED:
                await self.close(ev.reason or "meeting ended")
                return
            elif ev.status is Status.FAILED:
                self.failure = ev.reason
                await self.close(f"failed: {ev.reason}")
                return

    async def _watch_captions(self, captions) -> None:
        async for cap in captions:
            if self.on_caption:
                self.on_caption(cap)

    async def _watch_alone(self) -> None:
        await self.joined.wait()
        others_seen = False
        alone_since: float | None = None
        loop = asyncio.get_running_loop()
        tick = max(0.02, min(1.0, self.settings.alone_grace_seconds / 4))
        while not self.closed.is_set():
            others = [p for p in self.adapter.participants() if not p.is_self]
            if others:
                others_seen, alone_since = True, None
            elif others_seen:
                alone_since = alone_since if alone_since is not None else loop.time()
                if loop.time() - alone_since >= self.settings.alone_grace_seconds:
                    await self.close("everyone else left")
                    return
            await asyncio.sleep(tick)

    async def _watch_time_limit(self) -> None:
        try:
            await asyncio.wait_for(self.closed.wait(), self.settings.max_meeting_minutes * 60)
        except TimeoutError:
            await self.close(f"time limit of {self.settings.max_meeting_minutes:g} minutes reached")

    async def wait_joined(self, timeout: float | None = None) -> None:
        """Return once joined; raise if the call ended or failed first."""
        j = asyncio.create_task(self.joined.wait())
        c = asyncio.create_task(self.closed.wait())
        try:
            done, _ = await asyncio.wait({j, c}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            j.cancel()
            c.cancel()
        if not done:
            raise TimeoutError("did not join in time")
        if not self.joined.is_set():
            raise RuntimeError(f"did not join: {self.end_reason}")

    async def chat(self, text: str) -> None:
        try:
            await self.adapter.send_chat(text)
        except Exception as e:
            log.warning("could not post to the chat: %s", e)

    async def say(self, pcm: PcmSource) -> SpeechHandle:
        if self.adapter.muted:  # notetaker mode: nothing is ever sent
            return SilencedSpeech()
        return await self.adapter.speak(pcm)

    async def close(self, reason: str = "requested") -> None:
        if self._closing:
            await self.closed.wait()
            return
        self._closing = True
        self.end_reason = reason
        log.info("leaving: %s", reason)
        me = asyncio.current_task()
        await self.adapter.leave()
        self.closed.set()
        for t in self._tasks:
            if t is not me:
                t.cancel()

    async def wait_closed(self) -> str:
        await self.closed.wait()
        return self.end_reason


def format_caption(cap: Caption) -> str:
    m, s = divmod(int(cap.start), 60)
    return f"[{m:02d}:{s:02d}] {cap.speaker}: {cap.text}"
