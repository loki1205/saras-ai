"""Turn a MeetingRecord into a Briefing.

What Saras said, who asked what, the footer numbers: all come straight from the record.
Gemini only writes the English summary, finds extra asks and action items in the transcript, and
glosses quotes that are not in English. Everything it returns is checked against the record, and
anything that does not map back to a transcript line is dropped.
"""

from __future__ import annotations

import json
import re

from ..brain.cost import CostTracker
from ..brain.llm import LLM, LLMError
from ..brain.record import Deferred, MeetingRecord
from ..logs import log
from ..settings import Settings
from .model import ActionItem, Briefing, Footer, NeedsYou, SaidLine, control_notes, duration, meeting_title, participants

SYSTEM = """You write the facts section of a meeting briefing for {owner}, whose AI assistant Saras attended the meeting in their place.
Rules:
- Write ONLY in English. The transcript may be in Hindi, Tamil, Norwegian or a mix: summarise it in English.
- Use ONLY what is in the transcript. Never invent a person, task, date, decision or number. If unsure, leave it out.
- "summary": about 5 short bullets on what was covered and decided. Fewer if little happened; [] if nothing.
- "needs_you": things someone asked {owner} to do or answer. If one is an item of the "Already known" list, give that item's number as "known"; otherwise leave "known" out. Each has "line" (the transcript line number), "who" (the speaker of that line), "ask" (English, one sentence), "quote" (a short EXACT excerpt of that line, in its original language).
- "action_items": things OTHER people said they or someone else will do (not {owner}). Each has "line", "who", "item" (English).
- "glosses": for any line you quote that is not in English, {{"line": n, "gloss": "English meaning"}}.
Answer with one JSON object: {{"summary": [], "needs_you": [], "action_items": [], "glosses": []}}."""

MAX_TRANSCRIPT_CHARS = 60_000


def _lines(record: MeetingRecord) -> str:
    out = []
    for i, u in enumerate(record.transcript):
        lang = "" if u.language in ("en", "") else f" ({u.language})"
        out.append(f"[{i}] {u.speaker}{lang}: {u.text}")
    text = "\n".join(out)
    return text if len(text) <= MAX_TRANSCRIPT_CHARS else text[:MAX_TRANSCRIPT_CHARS] + "\n[transcript cut for length]"


def _prompt(record: MeetingRecord) -> str:
    known = [f"{i}. {d.speaker or 'someone'}: {d.item}" for i, d in enumerate(record.deferred + record.requests)]
    return ("## Already known to need the owner\n" + ("\n".join(known) if known else "(none)")
            + "\n\n## Transcript (line number in brackets)\n" + _lines(record))


STOP = {"a", "an", "the", "to", "of", "by", "on", "in", "and", "or", "is", "it", "for", "be", "can", "you", "that", "this", "with", "ada"}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"\w+", s.lower()) if w not in STOP}


def find_line(record: MeetingRecord, d: Deferred) -> int | None:
    """The transcript line, by the same speaker, that the logged item came from (best word overlap)."""
    want = _words(d.item)
    best, score = None, 0.0
    for i, u in enumerate(record.transcript):
        if d.speaker and u.speaker != d.speaker:
            continue
        have = _words(u.text)
        if not want or not have:
            continue
        s = len(want & have) / len(want)
        if s > score:
            best, score = i, s
    return best if score >= 0.5 else None


def _short(text: str, n: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _str(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def known_needs(record: MeetingRecord) -> list[NeedsYou]:
    items = []
    requests = {id(d) for d in record.requests}
    seen: set[tuple[str, str]] = set()
    for kind, source in (("question", record.deferred), ("request", record.requests)):
        for d in source:
            if kind == "question" and (id(d) in requests or d.kind == "commitment_request"):
                continue  # a deferred request is listed once, as a request
            if (d.item, d.speaker) in seen:
                continue
            seen.add((d.item, d.speaker))
            idx = find_line(record, d)
            u = record.transcript[idx] if idx is not None else None
            items.append(NeedsYou(who=d.speaker or "Someone", ask=d.item, kind=kind, line=idx,
                                  quote=_short(u.text) if u else ""))
    return items


def parse_reply(record: MeetingRecord, text: str) -> tuple[list[str], list[tuple[int | None, NeedsYou]], list[ActionItem], dict[int, str]]:
    """Check what Gemini returned against the record; keep only what maps back to a transcript line."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError("the briefing reply was not JSON") from e
    if not isinstance(data, dict):
        raise LLMError("the briefing reply was not an object")
    n = len(record.transcript)

    def valid_line(item) -> int | None:
        i = _int(item.get("line")) if isinstance(item, dict) else None
        return i if i is not None and 0 <= i < n else None

    summary = [_str(b) for b in data.get("summary") or [] if _str(b)][:8]
    needs, actions, glosses = [], [], {}
    for it in data.get("needs_you") or []:
        i = valid_line(it)
        ask = _str(it.get("ask")) if isinstance(it, dict) else ""
        if i is None or not ask:
            continue
        line = record.transcript[i]
        quote = _str(it.get("quote"))
        if quote and quote.lower() not in line.text.lower():
            quote = _short(line.text)  # not an exact excerpt: show the real line instead
        k = _int(it.get("known"))
        needs.append((k, NeedsYou(who=line.speaker or "Someone", ask=ask, kind="request", line=i, quote=quote or _short(line.text))))
    for it in data.get("action_items") or []:
        i = valid_line(it)
        item = _str(it.get("item")) if isinstance(it, dict) else ""
        if i is not None and item:
            actions.append(ActionItem(who=record.transcript[i].speaker or "Someone", item=item))
    for g in data.get("glosses") or []:
        i = valid_line(g)
        if i is not None and _str(g.get("gloss")):
            glosses[i] = _str(g["gloss"])
    return summary, needs, actions, glosses


def merge_needs(record: MeetingRecord, extra: list[tuple[int | None, NeedsYou]], glosses: dict[int, str]) -> list[NeedsYou]:
    """Deferred questions and requests from the record always show, worded as logged. Gemini can point one at
    its transcript line (when the matching by words failed, e.g. across languages) and add asks the brain missed."""
    items = known_needs(record)
    taken = {i.line for i in items if i.line is not None}
    for k, e in extra:
        if k is not None and 0 <= k < len(items):
            if items[k].line is None and e.line not in taken:
                items[k].line, items[k].quote = e.line, e.quote
                taken.add(e.line)
        elif e.line not in taken:
            items.append(e)
            taken.add(e.line)
    for it in items:
        if it.line is not None and record.transcript[it.line].language not in ("en", "") and it.line in glosses:
            it.gloss = glosses[it.line]
    return items


async def build_briefing(record: MeetingRecord, llm: LLM, settings: Settings) -> Briefing:
    tracker = CostTracker(1e9, settings.gemini_input_usd_per_mtok, settings.gemini_output_usd_per_mtok)
    notes: list[str] = []
    summary, extra, actions, glosses = [], [], [], {}
    if record.transcript:
        system = SYSTEM.format(owner=settings.owner.name)
        for attempt in (1, 2):
            try:
                r = await llm.complete(system, _prompt(record), max_tokens=2000)
                tracker.add(r)
                summary, extra, actions, glosses = parse_reply(record, r.text)
                break
            except LLMError as e:
                log.warning("briefing request %d failed: %s", attempt, e)
        else:
            notes.append("The summary could not be written (Gemini did not answer). Everything else below comes straight from the meeting record; the full transcript is attached.")
    secs, dur = duration(record)
    gpu_minutes = round(secs / 60, 1)
    footer = Footer(
        title=meeting_title(record),
        date=record.started_at[:16].replace("T", " "),
        duration=dur,
        participants=participants(record, settings),
        gpu_minutes=gpu_minutes,
        gpu_usd=round(gpu_minutes / 60 * settings.gpu_hourly_usd, 2),
        gemini_usd=round(float(record.cost.get("usd", 0.0)) + tracker.usd, 4),
    )
    if record.cost_cap_reached:
        notes.append("Saras hit the per-meeting cost cap, so it only deferred after that point.")
    if any(p.get("owner_present") for p in record.presence):
        notes.append(f"{record.owner or 'You'} was in this meeting, so Saras only took notes while {record.owner or 'you'} was there.")
    notes.extend(control_notes(record))
    said = [SaidLine(s.kind, s.text, s.reason, s.at, s.interrupted) for s in record.said if s.kind != "acknowledge"]
    return Briefing(meeting_title(record), merge_needs(record, extra, glosses), summary, said, actions, footer, notes)
