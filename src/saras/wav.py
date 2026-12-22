"""WAV helpers. Everything Saras sends or records is 16 kHz, mono, 16-bit PCM."""

from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np

from .types import SAMPLE_RATE


def resample(samples: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    if src_rate == dst_rate or len(samples) == 0:
        return samples
    n_out = int(round(len(samples) * dst_rate / src_rate))
    x_old = np.arange(len(samples)) / src_rate
    x_new = np.arange(n_out) / dst_rate
    return np.interp(x_new, x_old, samples)


def read_wav_16k_mono(path: str | Path | io.BytesIO) -> bytes:
    """Read any 8/16/32-bit PCM WAV and return 16 kHz mono 16-bit PCM bytes."""
    with wave.open(str(path) if not isinstance(path, io.BytesIO) else path, "rb") as w:
        ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
    elif width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648
    else:
        raise ValueError(f"Unsupported WAV sample width: {width} bytes")
    if ch > 1:
        data = data[: len(data) // ch * ch].reshape(-1, ch).mean(axis=1)
    data = resample(data, rate)
    return (np.clip(data, -1, 1) * 32767).astype("<i2").tobytes()


def write_wav(path: str | Path, pcm: bytes, sample_rate: int = SAMPLE_RATE) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)


def beep(seconds: float = 1.0, freq: float = 440.0) -> bytes:
    """A short test tone (16 kHz mono PCM), used by test-call when no WAV is given."""
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    fade = np.minimum(1, np.minimum(t, seconds - t) / 0.02)
    return (0.3 * fade * np.sin(2 * np.pi * freq * t) * 32767).astype("<i2").tobytes()
