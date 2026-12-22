"""Laptop mode (`--local`): faster-whisper small on CPU and Kokoro for a generic voice.

For development only: slower than the GPU and not the owner's voice. The heavy libraries are
imported on first use, so Saras starts and tests run without them (`pip install -e ".[local]"`).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import numpy as np

from ..wav import resample
from .sentences import split_sentences
from .types import SpeechService, Transcription

KOKORO_RATE = 24000


def float_to_pcm16(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


class LocalSpeechService(SpeechService):
    def __init__(self, whisper_model: str = "small", voice: str = "af_heart"):
        self.whisper_model, self.voice = whisper_model, voice
        self._whisper = None
        self._kokoro = None

    def _load_whisper(self):
        if self._whisper is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise RuntimeError('faster-whisper is not installed. Run: pip install -e ".[local]"') from e
            self._whisper = WhisperModel(self.whisper_model, device="cpu", compute_type="int8")
        return self._whisper

    def _load_kokoro(self):
        if self._kokoro is None:
            try:
                from kokoro import KPipeline
            except ImportError as e:
                raise RuntimeError('Kokoro is not installed. Run: pip install -e ".[local]"') from e
            self._kokoro = KPipeline(lang_code="a")  # American English
        return self._kokoro

    async def transcribe(self, pcm: bytes) -> Transcription:
        def run() -> Transcription:
            audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            segments, info = self._load_whisper().transcribe(audio, language=None, beam_size=1)
            return Transcription(" ".join(s.text.strip() for s in segments).strip(), info.language)

        return await asyncio.to_thread(run)

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        for sentence in split_sentences(text):
            def make(sentence=sentence) -> bytes:
                parts = [np.asarray(a, dtype=np.float32) for _, _, a in self._load_kokoro()(sentence, voice=self.voice)]
                audio = np.concatenate(parts) if parts else np.zeros(0, np.float32)
                return float_to_pcm16(resample(audio, KOKORO_RATE, 16000))

            yield await asyncio.to_thread(make)
