"""Live controls: Pause, Stop notes and Leave while Saras is in a meeting.

One service, used by the page, the CLI, the meeting chat and spoken requests alike, so all four behave
the same. It works on a running `Attend` (the pipeline from Story 3) and never talks to a platform
itself: speech is stopped through the attendant, the chat line goes through the session.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .briefing.model import mmss
from .logs import log

if TYPE_CHECKING:
    from .brain.attend import Attend

PAUSE, RESUME, STOP_NOTES, LEAVE = "pause", "resume", "stop_notes", "leave"
CONTROLS = (PAUSE, RESUME, STOP_NOTES, LEAVE)
# Anyone in the meeting may ask Saras to stop recording or to leave. Only the owner may pause or resume it.
ANYONE_MAY_ASK = (STOP_NOTES, LEAVE)
SOURCES = ("page", "cli", "chat", "voice")
STOPPED_NOTES_LINE = "Saras has stopped taking notes."

_P = {
    PAUSE: r"pause|hold on|stay quiet|be quiet",
    RESUME: r"resume|carry on|continue|come back|you can start again|start again",
    STOP_NOTES: r"stop (?:taking )?(?:the )?notes|stop (?:the )?record(?:ing)?|don'?t record|do not record|no more notes|stop transcribing",
    LEAVE: r"leave(?: the (?:meeting|call))?|you can (?:go|leave)|drop off|go away|exit",
}
_CHAT = {k: re.compile(rf"^\s*saras\s*[,:\-]?\s*(?:please\s+)?(?:{v})\s*[.!]*\s*$", re.I) for k, v in _P.items()}
_SAYS_SARAS = re.compile(r"\bsaras\b", re.I)
_SPOKEN = {
    PAUSE: re.compile(r"\b(?:pause|hold on)\b", re.I),
    RESUME: re.compile(r"\b(?:resume|carry on|come back|start again)\b", re.I),
    STOP_NOTES: re.compile(r"\b(?:stop (?:taking |the )*notes|stop (?:the )?record(?:ing)?|don'?t record|do not record|no more notes)\b", re.I),
    LEAVE: re.compile(r"\b(?:you can (?:leave|go)|please leave|leave (?:the )?(?:meeting|call)|drop off)\b|\bsaras[,:]?\s+leave\b", re.I),
}


def parse_chat_command(text: str) -> str | None:
    """`saras pause`, `saras resume`, `saras stop notes`, `saras leave` (and a few close wordings) typed in the chat."""
    for kind in (STOP_NOTES, PAUSE, RESUME, LEAVE):
        if _CHAT[kind].match(text):
            return kind
    return None


def parse_spoken_command(text: str) -> str | None:
    """A quick, no-LLM check for plain requests aimed at Saras ("Saras, pause", "Saras, you can leave").
    Anything subtler is left to the brain's `control` action."""
    if not _SAYS_SARAS.search(text) or len(text.split()) > 14:
        return None
    for kind in (STOP_NOTES, LEAVE, PAUSE, RESUME):
        if _SPOKEN[kind].search(text):
            return kind
    return None


class LiveControl:
    def __init__(self, attend: Attend):
        self.attend = attend
        self.paused = False
        self.notes_stopped = False
        self.leaving = False

    # ---- who is asking ------------------------------------------------------------

    def is_owner(self, who: str) -> bool:
        s = self.attend.settings.owner
        names = {n.casefold() for n in (*s.display_names, s.name)}
        return who.strip().casefold() in names

    @property
    def now(self) -> float:
        return self.attend.clock_s

    # ---- the three controls ---------------------------------------------------------

    async def pause(self) -> bool:
        """Stop speaking and recording; stay in the call. The gap is marked in the transcript and the briefing."""
        if self.paused or self.leaving:
            return False
        self.paused = True
        self.attend.record.pauses.append({"start": round(self.now, 1), "end": None})
        self.attend.adapter.muted = True  # the hard block, before anything else
        await self.attend.attendant.set_paused(True)
        log.info("paused at %s", mmss(self.now))
        return True

    async def resume(self) -> bool:
        if not self.paused or self.leaving:
            return False
        self.paused = False
        if self.attend.record.pauses and self.attend.record.pauses[-1]["end"] is None:
            self.attend.record.pauses[-1]["end"] = round(self.now, 1)
        await self.attend.attendant.set_paused(False)
        self.attend.apply_mute()
        log.info("resumed at %s", mmss(self.now))
        return True

    async def stop_notes(self, who: str = "", source: str = "page") -> bool:
        """Recording and transcript-keeping stop for the rest of the meeting. Saras can still give the update and answer."""
        if self.notes_stopped or self.leaving:
            return False
        self.notes_stopped = True
        rec = self.attend.attendant.stop_recording()
        rec.notes_stopped_at = round(self.now, 1)
        rec.control_log.append(_asked(who, source, "stop taking notes", self.now, self.is_owner(who)))
        log.info("notes stopped at %s", mmss(self.now))
        await self.attend.session.chat(STOPPED_NOTES_LINE)
        return True

    async def leave(self, who: str = "", source: str = "page") -> bool:
        """Leave at once; the briefing still goes out for what was captured."""
        if self.leaving:
            return False
        self.leaving = True
        rec = self.attend.record
        rec.control_log.append(_asked(who, source, "leave", self.now, self.is_owner(who)))
        self.attend.adapter.muted = True
        await self.attend.attendant.halt()  # speech stops now, through Story 1's stop()
        await self.attend.session.close(f"asked to leave ({source})")
        return True

    # ---- one entry point for every channel ------------------------------------------

    async def request(self, kind: str, who: str = "", source: str = "page") -> bool:
        """Do what was asked, if this person may ask it. `page` and `cli` are the owner at their own computer."""
        if kind not in CONTROLS:
            raise ValueError(f"unknown control {kind!r}")
        local = source in ("page", "cli")
        if kind not in ANYONE_MAY_ASK and not local and not self.is_owner(who):
            log.info("ignored %s from %s (%s): only the owner may do that", kind, who or "someone", source)
            return False
        who = who or self.attend.settings.owner.name
        if kind == PAUSE:
            return await self.pause()
        if kind == RESUME:
            return await self.resume()
        if kind == STOP_NOTES:
            return await self.stop_notes(who, source)
        return await self.leave(who, source)

    # ---- what the Live page shows -----------------------------------------------------

    def snapshot(self) -> dict:
        a = self.attend
        att = a.attendant
        lines = [] if self.notes_stopped or self.paused else [
            {"at": mmss(u.start), "speaker": u.speaker, "text": u.text} for u in a.record.transcript[-6:]]
        return {
            "live": not a.session.closed.is_set(),
            "joined": a.session.joined.is_set(),
            "title": a.record.title or a.record.url,
            "mode": "notetaker" if (att.notetaker or a.force_notetaker) else "stand-in",
            "paused": self.paused,
            "notes_stopped": self.notes_stopped,
            "elapsed_seconds": int(self.now),
            "transcript": lines,
        }


def _asked(who: str, source: str, what: str, at: float, owner: bool) -> str:
    how = {"page": "on the page", "cli": "from the command line", "chat": "in the chat", "voice": "out loud"}.get(source, source)
    if source in ("page", "cli"):
        return f"At {mmss(at)} the owner asked Saras to {what} ({how}); Saras did."
    name = who or "Someone"
    return f"At {mmss(at)} {name}{' (the owner)' if owner else ''} asked Saras {how} to {what}; Saras did."
