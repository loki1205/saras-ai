"""`saras prepare`: build the update and the work context from GitHub and notes."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..brain.llm import LLM
from ..logs import log
from ..settings import Settings
from .context import build_context
from .github import GitHubError, GitHubReader, Item
from .notes import NotesStore
from .update import clear_cancel, is_cancelled, is_edited, prepared_on, render_file, write_update
from .window import local_now, update_window

LEAD = timedelta(hours=1)


@dataclass
class Prepared:
    path: Path
    text: str  # what is in the file now (and what Saras will speak)
    written: bool
    kept_edit: bool = False
    github_ok: bool = True
    sources: str = ""


async def gather(settings: Settings, reader: GitHubReader | None, store: NotesStore, now: datetime,
                 days: int | None = None) -> tuple[list[Item], bool]:
    """GitHub activity for the context window. If GitHub can't be reached the notes still work."""
    if reader is None or not settings.github_repos:
        return [], True
    try:
        return await reader.activity(now - timedelta(days=days or settings.context_days)), True
    except GitHubError as e:
        log.warning("GitHub: %s; continuing with notes only", e)
        return [], False


def only_chosen(items: list[Item], repos) -> list[Item]:
    allowed = {r.lower() for r in repos}
    return [i for i in items if i.repo.lower() in allowed]


async def work_context(settings: Settings, reader: GitHubReader | None, store: NotesStore, now: datetime | None = None) -> str:
    now = local_now(settings.owner.time_zone, now)
    items, _ = await gather(settings, reader, store, now)
    return build_context(items, store.recent(settings.context_days, now), store.active_blockers(), now,
                         settings.owner.time_zone, settings.context_days, settings.max_context_tokens, settings.github_repos, settings.owner.name)


async def prepare(settings: Settings, reader: GitHubReader | None, store: NotesStore, llm: LLM, now: datetime | None = None,
                  path: Path | None = None, force: bool = False, meeting: datetime | None = None) -> Prepared:
    path = path or settings.update_path
    now = local_now(settings.owner.time_zone, now)
    day = (meeting or now).date()
    if not force and is_cancelled(path):
        log.info("the update was cancelled by the owner; not preparing another")
        return Prepared(path, path.read_text(encoding="utf-8") if path.is_file() else "", False, kept_edit=True)
    if not force and path.is_file() and is_edited(path):
        when = prepared_on(path)
        if when is None or when == day:  # hand-written, or edited today: keep the owner's wording
            log.info("update.md has been edited; keeping it")
            return Prepared(path, path.read_text(encoding="utf-8"), False, kept_edit=True)
        backup = path.with_suffix(path.suffix + ".bak")
        backup.write_text(path.read_text(), encoding="utf-8")
        log.info("update.md is an old edited version; saved as %s and writing a new one", backup)
    start, end = update_window(now, settings.working_days)
    items, ok = await gather(settings, reader, store, now)
    items = only_chosen(items, settings.github_repos)
    window_items = [i for i in items if i.kind in ("pr_open", "issue_assigned") or i.at >= start]
    notes = store.since(start)
    draft = await write_update(llm, settings.owner, window_items, notes, store.active_blockers())
    n_gh = sum(1 for i in window_items if i.kind not in ("pr_open", "issue_assigned"))
    sources = (f"{n_gh} GitHub items since {start:%a %d %b} from " + (", ".join(settings.github_repos) or "no repos")
               + f" and {len(notes)} notes" + ("" if ok else " (GitHub could not be reached)"))
    text = render_file(draft.text(), now, sources)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    clear_cancel(path)  # a fresh update is for the next meeting; an earlier cancel no longer applies
    return Prepared(path, text, True, github_ok=ok, sources=sources)


def parse_for(value: str, now: datetime) -> datetime:
    """`--for 10:00` (today, or tomorrow if that time has passed) or a full date and time."""
    v = value.strip()
    if m := re.fullmatch(r"(\d{1,2}):(\d{2})", v):
        t = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
        return t if t > now else t + timedelta(days=1)
    try:
        t = datetime.fromisoformat(v)
    except ValueError as e:
        raise ValueError(f"--for {value!r}: use HH:MM or YYYY-MM-DDTHH:MM") from e
    return t if t.tzinfo else t.replace(tzinfo=now.tzinfo)


async def prepare_for(settings: Settings, reader, store, llm, meeting: datetime, now: datetime | None = None,
                      sleep: Callable[[float], Awaitable] = asyncio.sleep, say: Callable[[str], None] = print, **kw) -> Prepared:
    """Wait until an hour before `meeting` (right away if that has passed), then prepare."""
    given = now
    now = local_now(settings.owner.time_zone, now)
    wait = (meeting - LEAD - now).total_seconds()
    if wait > 0:
        say(f"Waiting {wait / 60:.0f} minutes; will prepare at {meeting - LEAD:%a %H:%M}.")
        await sleep(wait)
        now = local_now(settings.owner.time_zone) if given is None else now + timedelta(seconds=wait)
    return await prepare(settings, reader, store, llm, now=now, meeting=meeting, **kw)
