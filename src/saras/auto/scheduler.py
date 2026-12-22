"""Runs each meeting's jobs (prepare, warm, join) when they fall due. Time comes from a clock object."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from ..logs import log
from .model import (ACTIVE, JOB_DROPPED, JOB_DONE, JOB_FAILED, JOB_ORDER, JOB_RUNNING, JOIN, PENDING, PREPARE, RUNNING, SCHEDULED, SKIP_MISSED,
                    SKIPPED, Job, Meeting)
from .store import JobStore

Handler = Callable[[Meeting], Awaitable[None]]


class Scheduler:
    def __init__(self, store: JobStore, clock, handlers: dict[str, Handler], late_start_minutes: float = 10,
                 on_missed: Callable[[Meeting], Awaitable[None]] | None = None):
        self.store, self.clock, self.handlers = store, clock, handlers
        self.late_start_s = late_start_minutes * 60
        self.on_missed = on_missed
        self._tasks: set[asyncio.Task] = set()

    def recover(self) -> None:
        """After a restart: jobs and meetings that were mid-run start over; the late-start rule then decides about joining."""
        self.store.reset_running_jobs()
        for m in self.store.meetings((RUNNING,)):
            self.store.set_state(m.id, SCHEDULED)

    async def tick(self) -> None:
        """Start every job that is due and not waiting for an earlier job of the same meeting."""
        now = self.clock.now()
        for job in self.store.pending_jobs():
            if job.due > now:
                continue
            m = self.store.get_meeting(job.meeting_id)
            if m is None or m.state not in ACTIVE:
                self.store.set_job(job.id, JOB_DROPPED)
                continue
            if self._blocked(job, m, now):
                continue
            if job.kind == JOIN and now > m.start + self.late_start_s:
                await self._missed(m, job, now)
                continue
            if now >= m.end:
                self.store.set_job(job.id, JOB_DROPPED)
                continue
            self.store.set_job(job.id, JOB_RUNNING)
            t = asyncio.create_task(self._run(job, m))
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)

    def _blocked(self, job: Job, m: Meeting, now: float) -> bool:
        earlier = JOB_ORDER[:JOB_ORDER.index(job.kind)]
        if job.kind == JOIN and now >= m.start:  # the meeting has begun: only the update is worth waiting for, not the GPU
            earlier = (PREPARE,)
        return any(j.kind in earlier and j.state in (PENDING, JOB_RUNNING) for j in self.store.jobs_of(job.meeting_id))

    async def _missed(self, m: Meeting, job: Job, now: float) -> None:
        mins = int((now - m.start) // 60)
        reason = (f"Saras was not running when the meeting started (the computer was probably off or asleep, or Saras was stopped), "
                  f"and it was already {mins} minutes old when Saras was back.")
        log.warning("%s: %s", m.title, reason)
        self.store.set_job(job.id, JOB_DROPPED)
        self.store.set_state(m.id, SKIPPED, SKIP_MISSED, reason)
        if self.on_missed:
            await self.on_missed(self.store.get_meeting(m.id))

    async def _run(self, job: Job, m: Meeting) -> None:
        try:
            await self.handlers[job.kind](m)
        except Exception as e:  # a failed prepare or warm must not stop the join
            log.error("%s job for %r failed: %s: %s", job.kind, m.title, type(e).__name__, e)
            self.store.set_job(job.id, JOB_FAILED)
        else:
            self.store.set_job(job.id, JOB_DONE)

    async def idle(self) -> None:
        """Wait for the jobs that are running (tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)
