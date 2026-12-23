"""Hints that help Whisper with accents and names: which languages to expect, and a short prompt.

Whisper guesses the language of every line. On short lines in accented English (Indian English, for one)
it often guesses wrong (Portuguese, Japanese...) and then writes nonsense. Listing the languages your
meetings use (`[speech] languages`) stops that; the prompt (the names in the meeting) helps it spell names.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

SHORT_S = 1.0  # shorter than this, Whisper's language guess is unreliable: take the first listed language


def choose_language(detected: str, probs: Iterable[tuple[str, float]] | None, allowed: Sequence[str],
                    seconds: float) -> str | None:
    """The language to transcribe in. None: keep Whisper's own guess (no languages listed, or it is allowed)."""
    allowed = [a.lower() for a in allowed if a]
    if not allowed:
        return None
    if len(allowed) == 1:
        return allowed[0]
    if seconds < SHORT_S:
        return allowed[0]
    if detected in allowed:
        return None
    best = max(((lang, p) for lang, p in (probs or []) if lang in allowed), key=lambda x: x[1], default=None)
    return best[0] if best else allowed[0]


def name_prompt(owner_names: Iterable[str], others: Iterable[str]) -> str:
    """A short prompt with the names Whisper should expect, e.g. "Standup with Ada, Divya and Saras." """
    seen: list[str] = []
    for n in [*owner_names, *others, "Saras"]:
        n = (n or "").strip()
        if n and "assistant" not in n.lower() and n.lower() not in {s.lower() for s in seen}:
            seen.append(n)
    seen = seen[:12]
    if len(seen) == 1:
        return f"Standup meeting with {seen[0]}."
    return f"Standup meeting with {', '.join(seen[:-1])} and {seen[-1]}."
