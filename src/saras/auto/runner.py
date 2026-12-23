"""The real thing the daemon runs for a meeting: Story 4's update, Story 2's GPU, Story 3's brain, Story 5's briefing."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from ..logs import log
from ..settings import Settings
from ..work.update import read_update
from .model import Meeting


class RealRunner:
    def __init__(self, settings: Settings, local: bool = False, update_notifier=None):
        from .notices import make_update_notifier

        self.settings, self.local = settings, local
        self.update_notifier = update_notifier or make_update_notifier(settings)
        self._attend = None

    async def prepare(self, m: Meeting) -> None:
        """Write update.md for this meeting (a hand-edited one is kept), then email "update ready"."""
        res = await self._prepare(m, force=False)
        if res is not None and res.written and not res.kept_edit:
            try:
                await self.update_notifier(m, read_update(self.settings.update_path))
            except Exception as e:  # the update is written either way
                log.warning("could not send the update-ready email: %s", e)

    async def regenerate(self) -> None:
        """The Update page's Regenerate: prepare again for the next meeting, ignoring edits."""
        await self._prepare(None, force=True)

    async def _prepare(self, m: Meeting | None, force: bool):
        from .. import cli
        from ..brain.llm import GeminiLLM
        from ..work.prepare import prepare

        llm = GeminiLLM(self.settings.require_gemini_key(), self.settings.gemini_model, fallback_model=self.settings.gemini_fallback_model)
        store, reader = cli._work_sources(self.settings)
        try:
            res = await prepare(self.settings, reader, store, llm, force=force,
                                meeting=datetime.fromtimestamp(m.start, ZoneInfo(self.settings.owner.time_zone)) if m else None)
        finally:
            store.close()
            await cli._close_reader(reader)
            await llm.close()
        log.info("update for %r %s", m.title if m else "the next meeting", "kept (edited by hand)" if res.kept_edit else "prepared")
        return res

    async def warm(self, m: Meeting) -> None:
        if self.local:
            return
        from ..speech import gpu

        await gpu.warm(self.settings)

    async def attend(self, m: Meeting) -> None:
        from .. import cli
        from ..types import JoinMode

        # Signed in falls back to a guest by itself if Google blocks the sign-in (Story 1).
        await cli.attend_url(self.settings, m.url, JoinMode(m.join_mode), self.settings.update_path, self.local, title=m.title,
                             signals=False, on_start=self._started, force_notetaker=m.notetaker_only)
        self._attend = None

    @property
    def live(self):
        """The running meeting's control service, or None."""
        return self._attend.live if self._attend is not None and not self._attend.session.closed.is_set() else None

    def _started(self, attend) -> None:
        self._attend = attend

    async def stop_current(self) -> None:
        if self._attend is not None:
            await self._attend.session.close("stopped by the daemon")

    async def cool(self) -> None:
        if self.local:
            return
        from ..speech import gpu

        await gpu.cool(self.settings)
