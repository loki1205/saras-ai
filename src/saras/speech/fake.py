"""A fake speech service for tests and demos: canned text and a tone, no GPU, no network."""

from __future__ import annotations

import asyncio
import math
import struct
from collections.abc import AsyncIterator

from .sentences import split_sentences
from .types import SpeechService, Transcription


def tone(ms: int, freq: float = 440.0, rate: int = 16000) -> bytes:
    n = rate * ms // 1000
    return struct.pack(f"<{n}h", *(int(6000 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))


class FakeSpeechService(SpeechService):
    def __init__(self, transcripts: list[str] | None = None, language: str = "en",
                 transcribe_delay: float = 0.0, sentence_delay: float = 0.0, sentence_ms: int = 100):
        self.transcripts = list(transcripts or [])
        self.language = language
        self.transcribe_delay, self.sentence_delay, self.sentence_ms = transcribe_delay, sentence_delay, sentence_ms
        self.transcribed: list[bytes] = []
        self.spoken: list[str] = []
        self.sentences_made = 0

    async def transcribe(self, pcm: bytes) -> Transcription:
        self.transcribed.append(pcm)
        if self.transcribe_delay:
            await asyncio.sleep(self.transcribe_delay)
        text = self.transcripts.pop(0) if self.transcripts else "hello"
        return Transcription(text, self.language)

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        self.spoken.append(text)
        for _ in split_sentences(text):
            if self.sentence_delay:
                await asyncio.sleep(self.sentence_delay)
            self.sentences_made += 1
            yield tone(self.sentence_ms)
