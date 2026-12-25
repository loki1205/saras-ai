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

import difflib
import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..settings import Owner

ACKNOWLEDGEMENT = "Good question, one sec."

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
        if self._owner_re.search(text) or self._sounds_like_us(text):
            return True
        if not self._pronoun.search(text):
            return False
        other_names = _first_names(others) - self._owner_names
        low = text.casefold()
        return not any(re.search(rf"\b{re.escape(n)}\b", low) for n in other_names if len(n) > 1)

    def _sounds_like_us(self, text: str) -> bool:
        """Speech recognition often mishears the names: "Saras" as "Sarah's", "Ada" as "Aida"."""
        targets = {"saras", *(n for n in self._owner_names if " " not in n and len(n) >= 3)}
        for word in re.findall(r"[A-Za-z']+", text):
            w = word.lower().replace("'s", "s").replace("'", "")
            for t in targets:
                if (len(w) >= len(t) - 1 and len(w) >= 3 and w[0] == t[0]
                        and difflib.SequenceMatcher(None, w, t).ratio() >= 0.75):
                    return True
        return False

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


# ---- sounding like a person -------------------------------------------------------------------------------

NATURAL_SYSTEM = """You turn a standup update into lines a friendly colleague would say out loud, in the third
person about {name} (for example "{name} wrapped up the login fix yesterday"). Warm, relaxed, natural rhythm,
contractions. Keep every fact exactly; add nothing, guess nothing. No labels such as "Blockers:", no lists.
Return JSON with string keys: "update" (all of it, 2 or 3 short sentences), "yesterday", "today", "blockers"
(one sentence each; empty string when the original has no such line)."""

_STOP = {"with", "that", "this", "from", "have", "been", "will", "they", "their", "about", "into", "today",
         "yesterday", "blockers", "blocker", "currently", "still", "also", "just", "there", "which"}


def _content(text: str) -> tuple[set[str], set[str]]:
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]*", text)
    names = {w.lower() for w in words[1:] if w[0].isupper() or any(ch.isdigit() for ch in w)}
    rest = {w.lower() for w in words if len(w) >= 4} - _STOP - names
    return names, rest


def keeps_the_facts(original: str, rewritten: str) -> bool:
    """A rewrite is used only if it keeps every name and number, and most of the other words."""
    if not rewritten.strip():
        return not original.strip()
    names, rest = _content(original)
    low = rewritten.lower()
    if any(n.rstrip("'s") not in low for n in names):
        return False
    if not rest:
        return True
    kept = sum(1 for w in rest if w[:5] in low)
    return kept / len(rest) >= 0.5


async def naturalize(llm, owner_name: str, answers: QuickAnswers) -> QuickAnswers:
    """Ask the LLM once for spoken versions of the update; keep the written ones wherever a rewrite fails."""
    import json

    if not answers.update or llm is None:
        return answers
    original = {"update": answers.update, "yesterday": answers.yesterday, "today": answers.today,
                "blockers": answers.blockers}
    try:
        r = await llm.complete(NATURAL_SYSTEM.format(name=owner_name), json.dumps(original), max_tokens=400)
        text = r.text if hasattr(r, "text") else str(r)
        data = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except Exception:  # noqa: BLE001 - the written versions are fine too
        return answers
    out = {}
    for k, v in original.items():
        new = str(data.get(k) or "").strip() if isinstance(data, dict) else ""
        out[k] = new if v and new and keeps_the_facts(v, new) else v
    return QuickAnswers(out["update"], out["yesterday"], out["today"], out["blockers"])
