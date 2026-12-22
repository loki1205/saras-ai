"""The short emails Saras sends when it will not (or could not) attend a meeting."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from ..briefing.sender import send_notice
from ..logs import log
from ..settings import Settings
from .model import FAILED, SKIP_CONFLICT, SKIP_MISSED, SKIP_NOT_MEET, Meeting


def notice_text(settings: Settings, m: Meeting) -> tuple[str, str]:
    when = m.when(settings.owner.time_zone)
    if m.state == FAILED:
        subject, lead = f"Saras could not attend {m.title!r} ({when})", "Saras tried to attend this meeting but it did not work out."
    elif m.skip_kind == SKIP_CONFLICT:
        subject, lead = f"Saras skipped {m.title!r} ({when}): overlaps another meeting", "Saras attends one meeting at a time, so it will not be at this one."
    elif m.skip_kind == SKIP_NOT_MEET:
        subject, lead = f"Saras skipped {m.title!r} ({when}): not a Google Meet link", "Saras only joins Google Meet in this version."
    elif m.skip_kind == SKIP_MISSED:
        subject, lead = f"Saras missed {m.title!r} ({when})", "Saras was not able to join this meeting in time."
    else:
        subject, lead = f"Saras will not attend {m.title!r} ({when})", "Saras will not be at this meeting."
    body = f"{lead}\n\nMeeting: {m.title}\nWhen: {when} ({settings.owner.time_zone})\nWhy: {m.reason}\n"
    if m.url:
        body += f"Link: {m.url}\n"
    body += f"\nNo briefing will follow for this meeting, so {settings.owner.name} may want to catch up on it another way."
    return subject, body


def make_notifier(settings: Settings, send: Callable[[Settings, str, str], Awaitable[bool]] = send_notice) -> Callable[[Meeting], Awaitable[bool]]:
    """An async `notify(meeting) -> sent` for the daemon and the calendar sync."""
    warned = False

    async def notify(m: Meeting) -> bool:
        nonlocal warned
        if not (settings.gmail_address and settings.gmail_app_password and settings.briefing_recipient):
            if not warned:
                log.warning("cannot email notices (Gmail is not set up); skipped meetings are only listed by `saras upcoming`")
                warned = True
            return False
        return await send(settings, *notice_text(settings, m))

    return notify
