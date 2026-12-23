"""Voice activity detection: cut the mixed meeting audio into utterances.

An utterance ends after about 400 ms of silence. The detector is pluggable: Silero VAD in real
use (needs the `local`/`vad` extras), a simple energy detector in tests.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Protocol

import numpy as np

from ..types import BYTES_PER_SAMPLE, SAMPLE_RATE, AudioFrame
from .types import SpeechSegment

WINDOW = 512  # samples per detector window (32 ms at 16 kHz), what Silero expects
WINDOW_BYTES = WINDOW * BYTES_PER_SAMPLE
WINDOW_S = WINDOW / SAMPLE_RATE


class VoiceDetector(Protocol):
    def probability(self, window: np.ndarray) -> float:
        """window: float32 in [-1, 1], WINDOW samples. Returns speech probability."""

    def reset(self) -> None: ...


class EnergyDetector:
    """Loudness-based detector. Crude, but dependency-free: used in tests and as a fallback."""

    def __init__(self, threshold: float = 0.02):
        self.threshold = threshold

    def probability(self, window: np.ndarray) -> float:
        return 1.0 if float(np.sqrt(np.mean(window**2))) >= self.threshold else 0.0

    def reset(self) -> None:
        pass


class SileroDetector:
    def __init__(self) -> None:
        try:
            import torch
            from silero_vad import load_silero_vad
        except ImportError as e:  # pragma: no cover
            raise RuntimeError('Silero VAD is not installed. Run: pip install -e ".[local]"') from e
        self._torch = torch
        self._model = load_silero_vad()

    def probability(self, window: np.ndarray) -> float:  # pragma: no cover - needs torch
        return float(self._model(self._torch.from_numpy(window), SAMPLE_RATE).item())

    def reset(self) -> None:  # pragma: no cover
        self._model.reset_states()


class VadSegmenter:
    def __init__(self, detector: VoiceDetector | None = None, threshold: float = 0.5,
                 end_silence_ms: int = 400, min_speech_ms: int = 200, pad_ms: int = 100,
                 max_utterance_s: float = 30.0, early_pause_ms: int = 100,
                 on_pause: Callable[[int, bytes], None] | None = None):
        """on_pause(id, pcm): called as soon as a speaker pauses (early_pause_ms of silence), with the speech
        so far, so it can be transcribed while the segmenter waits to be sure the turn has ended. If the turn
        does end there, the segment carries `early=id`: that transcription covers it."""
        self.detector = detector or EnergyDetector()
        self.on_pause = on_pause
        self.early_windows = max(1, round(early_pause_ms / 1000 / WINDOW_S))
        self._early_id = 0
        self.threshold = threshold
        self.end_windows = max(1, round(end_silence_ms / 1000 / WINDOW_S))
        self.min_windows = max(1, round(min_speech_ms / 1000 / WINDOW_S))
        self.pad_windows = round(pad_ms / 1000 / WINDOW_S)
        self.max_windows = round(max_utterance_s / WINDOW_S)
        self._buf = bytearray()
        self._buf_start_s = 0.0  # time of the first byte in _buf
        self._started = False
        self._reset_state()

    def _reset_state(self) -> None:
        self._windows: list[bytes] = []  # windows of the current utterance (plus leading pad)
        self._lead: list[bytes] = []  # recent silent windows, used as leading pad
        self._speech_start_s = 0.0
        self._silence = 0
        self._speech_windows = 0
        self._in_speech = False
        self._early: int | None = None  # the early transcription that is still valid for this utterance

    def feed(self, frame: AudioFrame) -> list[SpeechSegment]:
        """Add a frame; return any utterances that finished."""
        if not self._started:
            self._buf_start_s, self._started = frame.timestamp_ms / 1000, True
        self._buf.extend(frame.pcm)
        out: list[SpeechSegment] = []
        while len(self._buf) >= WINDOW_BYTES:
            win = bytes(self._buf[:WINDOW_BYTES])
            del self._buf[:WINDOW_BYTES]
            t = self._buf_start_s
            self._buf_start_s += WINDOW_S
            seg = self._step(win, t)
            if seg:
                out.append(seg)
        return out

    def flush(self) -> list[SpeechSegment]:
        """End of stream: emit an utterance still in progress."""
        if self._in_speech and self._speech_windows >= self.min_windows:
            seg = self._emit(self._buf_start_s)
            return [seg]
        self._reset_state()
        return []

    def _step(self, win: bytes, t: float) -> SpeechSegment | None:
        samples = np.frombuffer(win, dtype="<i2").astype(np.float32) / 32768
        speech = self.detector.probability(samples) >= self.threshold
        if not self._in_speech:
            if speech:
                self._in_speech = True
                self._windows = [*self._lead, win]
                self._speech_start_s = t - len(self._lead) * WINDOW_S
                self._speech_windows, self._silence = 1, 0
            else:
                self._lead = (self._lead + [win])[-self.pad_windows:] if self.pad_windows else []
            return None
        self._windows.append(win)
        if speech:
            self._speech_windows += 1
            self._silence = 0
            self._early = None  # they kept talking: the early transcription is missing words now
        else:
            self._silence += 1
            if (self.on_pause is not None and self._silence == self.early_windows
                    and self._speech_windows >= self.min_windows and self._silence < self.end_windows):
                self._early_id += 1
                self._early = self._early_id
                self.on_pause(self._early, self._trimmed_pcm())
        if self._silence >= self.end_windows or len(self._windows) >= self.max_windows:
            if self._speech_windows >= self.min_windows:
                return self._emit(t + WINDOW_S)
            self._reset_state()
            self.detector.reset()
        return None

    def _trimmed(self) -> list[bytes]:
        # drop trailing silence beyond the padding
        trim = max(0, self._silence - self.pad_windows)
        return self._windows[: len(self._windows) - trim] if trim else self._windows

    def _trimmed_pcm(self) -> bytes:
        return b"".join(self._trimmed())

    def _emit(self, end_s: float) -> SpeechSegment:
        windows = self._trimmed()
        seg = SpeechSegment(b"".join(windows), self._speech_start_s, self._speech_start_s + len(windows) * WINDOW_S,
                            early=self._early)
        self._reset_state()
        self.detector.reset()
        return seg


async def segments(frames: AsyncIterator[AudioFrame], segmenter: VadSegmenter | None = None) -> AsyncIterator[SpeechSegment]:
    seg = segmenter or VadSegmenter()
    async for frame in frames:
        for s in seg.feed(frame):
            yield s
    for s in seg.flush():
        yield s
