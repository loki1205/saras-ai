"""Speech data types and the SpeechService interface (implemented by Modal, local and fake)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True)
class Transcription:
    text: str
    language: str  # ISO code detected per utterance, e.g. "en", "hi", "ta", "no"


@dataclass(frozen=True)
class SpeechSegment:
    """One stretch of speech cut out by the VAD. Times are seconds from the recording start."""

    pcm: bytes  # 16 kHz mono 16-bit
    start: float
    end: float
    early: int | None = None  # id of an early transcription that already covers all of this speech


@dataclass(frozen=True)
class Utterance:
    speaker: str
    text: str
    language: str
    start: float
    end: float


class SpeechService(ABC):
    @abstractmethod
    async def transcribe(self, pcm: bytes) -> Transcription:
        """16 kHz mono 16-bit PCM of one utterance -> text in its own language, plus the language."""

    @abstractmethod
    def speak(self, text: str) -> AsyncIterator[bytes]:
        """Async stream of 16 kHz mono 16-bit PCM. The first sentence arrives before the rest is made."""

    async def close(self) -> None:  # pragma: no cover - optional
        return None
