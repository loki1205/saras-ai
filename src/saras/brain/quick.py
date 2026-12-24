"""Fast answers for the questions every standup asks, without waiting for the LLM or the voice model.

When Saras starts standing in, it voices the owner's update ahead of time: the whole update and each
part (Yesterday, Today, Blockers). A question like "Saras, what's Ada working on today?" is then
recognised from its words alone and the right clip plays at once. Requests that would commit the owner
("can he finish this by Friday?") get the deferral, also voiced ahead. Anything else addressed to Saras
can get a short "Let me check." while the LLM works out the real answer.

Everything here is about the owner's own update, word for word, so no answer can say anything new.
English only: other languages simply go the normal (LLM) way.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..settings import Owner

ACKNOWLEDGEMENT = "Let me check."

_LABEL = re.compile(r"^\s*(?:[-*]\s*)?(yesterday|today|blockers?)\s*[:\-–]\s*(.+?)\s*$", re.I)
_NO_BLOCKERS = re.compile(r"^(none|no(ne)?\.?|nothing|n/?a|no blockers?)\.?$", re.I)

_QUESTION = re.compile(r"\?|\b(what|what's|whats|how|how's|anything|any blockers?|tell us|share|go ahead|your turn|your update|over to you)\b", re.I)
# a question that starts with its verb ("Is anything blocking him", "Did Ada ..."), after fillers and names
_LEAD = re.compile(r"^(?:(?:so|and|ok|okay|alright|right|now|then|hey|um|uh|saras),?\s+|\w+,\s+){0,3}?"
                   r"(is|are|was|were|does|did|has|have|any)\b", re.I)
_REQUEST = re.compile(r"\b(can|could|will|would|should)\s+(\w+)\b.*?"
                      r"\b(by|before|until|finish|complete|deliver|ship|take|handle|pick up|own|do it|get it|have it|"
                      r"make it|review|fix|look into|help|cover|commit|promise|send|join|present|start|deadline)\b", re.I)
_INTENTS = {
    "blockers": re.compile(r"\bblock\w*|\bstuck\b|\bimpediments?\b|\bwaiting (on|for)\b|\bbrought in\b", re.I),
    "yesterday": re.compile(r"\byesterday\b|\blast (day|time|standup)\b|\bdid (he|they)\b|\bget done\b", re.I),
    "today": re.compile(r"\btoday\b|\bworking on\b|\bdoing\b|\bup to\b|\bplans?\b|\bfocus\w*\b|\bnext\b", re.I),
    "update": re.compile(r"\bupdates?\b|\bstatus\b|\bstand-?up\b|\byour turn\b|\bgo ahead\b|\bover to you\b|\bhow('?s| is) (he|it) (doing|going)\b", re.I),
}


@dataclass(frozen=True)
class QuickAnswers:
    """The owner's update, ready to speak: whole and by part. Empty strings mean "not available"."""

    update: str = ""
    yesterday: str = ""
    today: str = ""
    blockers: str = ""

    def lines(self) -> list[str]:
        return [t for t in (self.update, self.today, self.blockers, self.yesterday) if t]

    def get(self, kind: str) -> str:
        return getattr(self, kind, "") if kind in ("update", "yesterday", "today", "blockers") else ""


def from_update(update: str, cancelled_marker: str = "") -> QuickAnswers:
    """Build the answers from update.md's text ("Yesterday: ...", "Today: ...", "Blockers: ...").
    An update without those labels can still be given whole; a cancelled update gives nothing."""
    text = (update or "").strip()
    if not text or (cancelled_marker and text == cancelled_marker.strip()):
        return QuickAnswers()
    parts: dict[str, str] = {}
    other: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.strip().startswith("<!--"):
            continue
        m = _LABEL.match(line)
        if not m:
            other.append(line.strip())
            continue
        label, body = m.group(1).lower(), m.group(2).strip()
        if label.startswith("blocker"):
            parts["blockers"] = "No blockers." if _NO_BLOCKERS.match(body) else f"Blockers: {_sentence(body)}"
        else:
            parts[label] = f"{label.capitalize()}, {_lower_first(_sentence(body))}"
    if not parts:  # free text: only the whole update
        return QuickAnswers(update=" ".join(other))
    whole = " ".join(p for p in (parts.get("yesterday"), parts.get("today"), parts.get("blockers"), *other) if p)
    return QuickAnswers(whole, parts.get("yesterday", ""), parts.get("today", ""), parts.get("blockers", ""))


def _sentence(s: str) -> str:
    s = s.strip()
    return s if s.endswith((".", "!", "?")) else s + "."


def _lower_first(s: str) -> str:
    # "Ada finished" stays; "Finished the fix" -> "finished the fix"
    words = s.split(" ", 1)
    if words[0][:1].isupper() and words[0][1:].islower() and words[0].lower() in _COMMON_STARTS:
        return words[0].lower() + (" " + words[1] if len(words) > 1 else "")
    return s


_COMMON_STARTS = {"finished", "fixed", "worked", "working", "reviewed", "shipped", "merged", "started", "continuing",
                  "on", "the", "still", "wrapped", "completed", "wrote", "writing", "will", "plan", "planning", "looking"}


def _first_names(names: Iterable[str]) -> set[str]:
    out = set()
    for n in names:
        n = n.strip()
        if n:
            out.add(n.casefold())
            out.add(n.split()[0].casefold())
    return out


class Router:
    """Decides from the words alone whether a line can be answered at once.

    route() returns "update", "yesterday", "today", "blockers", "defer", "acknowledge" or None.
    It only answers lines about the owner (their name, "Saras", or he/his/him while no one else is named).
    """

    def __init__(self, owner: Owner, answers: QuickAnswers, acknowledge: bool = True):
        self.owner, self.answers, self.acknowledge = owner, answers, acknowledge
        self._owner_names = _first_names([owner.name, *owner.display_names])
        self._owner_re = re.compile(r"\b(%s|saras)\b" % "|".join(re.escape(n) for n in sorted(self._owner_names, key=len, reverse=True)), re.I)
        self._pronoun = re.compile(r"\b(he|his|him|he's|she|her|hers|she's|they|them|their)\b", re.I)

    def addressed(self, text: str, others: Iterable[str] = ()) -> bool:
        if self._owner_re.search(text):
            return True
        if not self._pronoun.search(text):
            return False
        other_names = _first_names(others) - self._owner_names
        low = text.casefold()
        return not any(re.search(rf"\b{re.escape(n)}\b", low) for n in other_names if len(n) > 1)

    def route(self, text: str, others: Iterable[str] = ()) -> str | None:
        text = (text or "").strip()
        # Standup questions are short. A long line is someone's own update, or Whisper making things up.
        if len(text) < 4 or len(text) > 200 or not self.addressed(text, others):
            return None
        if _REQUEST.search(text):
            return "defer"
        if not (_QUESTION.search(text) or _LEAD.match(text)):
            return None
        found = {k for k, rx in _INTENTS.items() if rx.search(text)}
        if len(found) > 1 or found == {"update"}:
            kind = "update"
        elif found:
            kind = next(iter(found))
        else:
            kind = ""
        if kind and self.answers.get(kind):
            return kind
        if kind and self.answers.update:  # asked for a part the update does not label: give it whole
            return "update"
        return "acknowledge" if self.acknowledge else None
