"""`saras daemon`: reads Saras's calendar, keeps the schedule and attends each meeting without any command."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

from ..logs import log
from .clock import SystemClock
from .gcal import CalendarApi
from .model import DONE, FAILED, RUNNING, SCHEDULED, SKIP_CONFLICT, SKIPPED, Meeting, JOIN, PREPARE, WARM
from .scheduler import Scheduler
from .store import JobStore
from .sync import sync_calendar

Notify = Callable[[Meeting], Awaitable[bool]]


class Runner(Protocol):
    """What the daemon does for a meeting. The real one uses Stories 1 to 5; tests use a fake."""

    async def prepare(self, m: Meeting) -> None: ...
    async def warm(self, m: Meeting) -> None: ...
    async def attend(self, m: Meeting) -> None: ...  # join, take part, leave, send the briefing
    async def cool(self) -> None: ...
    async def stop_current(self) -> None: ...


class Daemon:
    def __init__(self, settings, store: JobStore, api: CalendarApi | None, runner: Runner, clock=None, notify: Notify | None = None):
        self.settings, self.store, self.api, self.runner = settings, store, api, runner
        self.clock = clock or SystemClock()
        self.notify = notify
        self.current: Meeting | None = None
        self.next_sync = 0.0
        self.scheduler = Scheduler(store, self.clock, {PREPARE: runner.prepare, WARM: runner.warm, JOIN: self._join},
                                   settings.late_start_minutes)

    async def start(self) -> None:
        """Resume the schedule from the store, then read the calendar at once."""
        self.scheduler.recover()
        await self.sync()

    async def sync(self) -> None:
        self.next_sync = self.clock.now() + self.settings.calendar_poll_minutes * 60
        if self.api is None:
            await self._notices()
            return
        try:
            await sync_calendar(self.settings, self.store, self.api, self.clock.now(), self.notify)
        except Exception as e:  # the calendar being down must never stop meetings already scheduled
            log.warning("calendar poll failed: %s: %s", type(e).__name__, e)

    async def _notices(self) -> None:
        from .sync import send_notices
        if self.notify:
            await send_notices(self.store, self.notify)

    async def step(self) -> None:
        """One turn of the loop: poll the calendar when it is time, start due jobs, notice a skip of the meeting we are in."""
        if self.clock.now() >= self.next_sync:
            await self.sync()
        await self.scheduler.tick()
        if self.current is not None:
            m = self.store.get_meeting(self.current.id)
            if m is not None and m.state == SKIPPED:
                log.info("leaving %r: skipped by the owner", m.title)
                await self.runner.stop_current()

    async def run(self, stop: asyncio.Event, tick_s: float = 1.0) -> None:
        await self.start()
        try:
            while not stop.is_set():
                await self.step()
                try:
                    await asyncio.wait_for(stop.wait(), tick_s)
                except TimeoutError:
                    pass
        finally:
            await self.shutdown()

    async def shutdown(self) -> None:
        if self.current is not None:
            await self.runner.stop_current()
        await self.scheduler.idle()
        await self.scheduler.stop()

    async def _join(self, m: Meeting) -> None:
        if self.current is not None:  # a meeting ran over into this one
            self.store.set_state(m.id, SKIPPED, SKIP_CONFLICT, f"Saras was still in {self.current.title!r} when this one started.")
            self.store.mark(m.id, notified=False)
            await self._notices()
            return
        self.current = m
        self.store.set_state(m.id, RUNNING)
        try:
            await self.runner.attend(m)
        except Exception as e:
            log.error("attending %r failed: %s: %s", m.title, type(e).__name__, e)
            self.store.set_state(m.id, FAILED, reason=f"{type(e).__name__}: {e}")
            if self.notify:
                await self.notify(self.store.get_meeting(m.id))
            raise
        else:
            if (cur := self.store.get_meeting(m.id)) and cur.state == RUNNING:
                self.store.set_state(m.id, DONE)
        finally:
            self.current = None
            await self._cool()

    async def _cool(self) -> None:
        """Stop the GPU after a meeting, unless the next one is about to start and needs it."""
        soon = self.clock.now() + (self.settings.warm_lead_minutes + 10) * 60
        if any(m.start <= soon for m in self.store.meetings((SCHEDULED,))):
            return
        try:
            await self.runner.cool()
        except Exception as e:
            log.warning("could not stop the GPU: %s", e)
