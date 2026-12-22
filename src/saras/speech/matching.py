"""Give each utterance the speaker whose Meet caption overlaps it most in time."""

from __future__ import annotations

from collections.abc import Iterable

from ..types import Caption

UNKNOWN = "Unknown"


def match_speaker(start: float, end: float, captions: Iterable[Caption]) -> str:
    """Speaker of the caption with the largest time overlap; no overlap -> "Unknown".

    Ties go to the caption that started first, so the result is stable.
    """
    best, best_overlap = UNKNOWN, 0.0
    for cap in sorted(captions, key=lambda c: (c.start, c.end, c.speaker)):
        overlap = min(end, cap.end) - max(start, cap.start)
        if overlap > best_overlap:
            best, best_overlap = cap.speaker, overlap
    return best
