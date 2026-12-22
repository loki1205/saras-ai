"""Deliver a briefing: build, save locally, send, then clean up. Also `show` and `resend`."""

from __future__ import annotations

import asyncio
from pathlib import Path

from ..brain.llm import LLM
from ..brain.record import MeetingRecord
from ..logs import log
from ..settings import ConfigError, Settings
from . import outbox
from .builder import build_briefing
from .sender import Sleep, send_with_retries


def meeting_id(record_path: Path) -> str:
    return record_path.stem


def find_record(settings: Settings, ref: str) -> Path | None:
    """A meeting's record JSON by id, unique prefix, path or `latest`."""
    p = Path(ref)
    if p.suffix == ".json" and p.is_file():
        return p
    files = sorted(settings.meetings_dir.glob("*.json")) if settings.meetings_dir.is_dir() else []
    if ref == "latest":
        return files[-1] if files else None
    hits = [f for f in files if f.stem == ref] or [f for f in files if f.stem.startswith(ref)]
    return hits[0] if len(hits) == 1 else None


def resolve(settings: Settings, ref: str) -> str:
    """The meeting id for `ref`, from saved briefings or records."""
    ids = outbox.list_ids(settings)
    if ref == "latest":
        rec = find_record(settings, ref)
        cands = ids + ([rec.stem] if rec else [])
        if not cands:
            raise ConfigError("No meetings or briefings found yet.")
        return sorted(cands)[-1]
    hits = [i for i in ids if i == ref] or [i for i in ids if i.startswith(ref)]
    if len(hits) == 1:
        return hits[0]
    rec = find_record(settings, ref)
    if rec:
        return meeting_id(rec)
    raise ConfigError(f"No unique meeting matching {ref!r}. Meetings: {', '.join(ids) or 'none'}")


def cleanup_meeting(settings: Settings, record_path: Path) -> list[Path]:
    """After a successful send: delete the meeting's record, transcript and audio from this computer,
    unless `keep_meetings` is on. (Nothing about the meeting is stored on Modal: speech is streamed and not kept.)
    The briefing itself stays in the outbox for `briefing_keep_days`."""
    if settings.keep_meetings:
        return []
    gone = []
    for f in record_path.parent.glob(f"{record_path.stem}*"):
        if f.is_file():
            f.unlink()
            gone.append(f)
    if gone:
        log.info("deleted meeting data after sending the briefing: %s", ", ".join(f.name for f in gone))
    return gone


async def ensure_briefing(settings: Settings, ref: str, llm: LLM | None) -> outbox.Saved:
    """The saved briefing for `ref`; built from the meeting record first if there is none yet."""
    mid = resolve(settings, ref)
    saved = outbox.load(settings, mid)
    if saved:
        return saved
    rec_path = find_record(settings, mid)
    if rec_path is None or llm is None:
        raise ConfigError(f"No briefing or meeting record for {mid!r}.")
    record = MeetingRecord.load(rec_path)
    return outbox.save(settings, mid, record, await build_briefing(record, llm, settings))


async def deliver(settings: Settings, record_path: Path, llm: LLM, sleep: Sleep = asyncio.sleep) -> outbox.Saved:
    """Build the briefing from the saved record and save it locally, then send it and clean up.
    Never raises for a failed send: the briefing is already on disk and `saras briefing resend` retries."""
    record = MeetingRecord.load(record_path)
    saved = outbox.save(settings, meeting_id(record_path), record, await build_briefing(record, llm, settings))
    await send_saved(settings, saved, sleep=sleep)
    outbox.purge_old(settings)
    return saved


async def send_saved(settings: Settings, saved: outbox.Saved, sleep: Sleep = asyncio.sleep) -> bool:
    try:
        ok = await send_with_retries(settings, saved, sleep=sleep)
    except ConfigError as e:
        log.warning("briefing saved in %s but not sent: %s", saved.dir, e)
        outbox.update_status(saved, last_error=str(e))
        return False
    if ok:
        rec = find_record(settings, saved.id)
        if rec:
            cleanup_meeting(settings, rec)
    return ok
