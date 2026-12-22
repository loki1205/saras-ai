"""Split a reply into sentences so the first one can be spoken while the rest is still being made."""

from __future__ import annotations

import re

_SPLIT = re.compile(r"(?<=[.!?।])\s+|\n+")


def split_sentences(text: str, max_chars: int = 300) -> list[str]:
    out: list[str] = []
    for part in _SPLIT.split(text.strip()):
        part = part.strip()
        while len(part) > max_chars:  # very long run-on: cut at the last space before the limit
            cut = part.rfind(" ", 0, max_chars)
            cut = cut if cut > 0 else max_chars
            out.append(part[:cut].strip())
            part = part[cut:].strip()
        if part:
            out.append(part)
    return out
