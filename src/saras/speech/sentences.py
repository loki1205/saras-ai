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


def quick_start(parts: list[str], longer_than: int = 60) -> list[str]:
    """Split a long first sentence at its first comma, so the first audio is ready sooner.
    The voice model makes a whole piece before any of it plays: a short first piece starts the reply earlier."""
    if not parts or len(parts[0]) <= longer_than:
        return parts
    first = parts[0]
    cut = first.find(", ", 15)
    if cut == -1 or cut > len(first) - 15:
        return parts
    return [first[: cut + 1].strip(), first[cut + 1 :].strip(), *parts[1:]]


def natural_chunks(text: str) -> list[str]:
    """How a reply is voiced. Each piece is spoken with its own intonation, so cutting a reply into many short
    pieces sounds robotic. Up to two sentences go in one piece; longer replies are the first sentence (so it
    starts sooner), then the rest together."""
    parts = split_sentences(text)
    if len(parts) <= 2:
        return [" ".join(parts)] if parts else []
    return [parts[0], " ".join(parts[1:])]
