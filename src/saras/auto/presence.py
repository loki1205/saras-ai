"""Is the owner in the meeting? Then Saras is a silent notetaker."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from ..adapter import MeetingAdapter
from ..settings import Owner
from ..types import Participant


def is_owner(p: Participant, owner: Owner) -> bool:
    """The participant is the owner: their display name is one of the owner's configured names, exactly.
    Saras itself ("Saras (Ada's AI assistant)") never counts, even though it carries the owner's name."""
    if p.is_self:
        return False
    name = " ".join(p.name.split()).casefold()
    if name == owner.bot_display_name.casefold() or "ai assistant" in name or name.startswith("saras"):
        return False
    return name in {" ".join(n.split()).casefold() for n in owner.display_names}


def owner_present(adapter: MeetingAdapter, owner: Owner) -> bool:
    return any(is_owner(p, owner) for p in adapter.participants())


class PresenceWatcher:
    """Tells `on_change(present)` whenever the owner comes or goes, looking at the participant list."""

    def __init__(self, adapter: MeetingAdapter, owner: Owner, on_change: Callable[[bool], Awaitable[None]], interval: float = 0.25):
        self.adapter, self.owner, self.on_change, self.interval = adapter, owner, on_change, interval
        self.present = False

    def check(self) -> bool:
        return owner_present(self.adapter, self.owner)

    async def run(self) -> None:
        while True:
            now = self.check()
            if now != self.present:
                self.present = now
                await self.on_change(now)
            await asyncio.sleep(self.interval)
