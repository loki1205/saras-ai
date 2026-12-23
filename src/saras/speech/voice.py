"""The owner's voice sample: check it, convert it, and upload it to a private Modal volume.

The sample is never written into the repo or the logs; the converted copy is a temporary file
that is deleted right after upload.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..settings import Settings
from ..wav import resample

TARGET_RATE = 24000  # Chatterbox's native rate
MIN_SECONDS, MAX_SECONDS = 10.0, 30.0
MIN_RMS_DBFS = -35.0  # quieter than this is "too quiet"
CLIP_LEVEL = 0.999
MAX_CLIPPED_FRACTION = 0.001  # more than 0.1% of samples at full scale is "clipped"
REMOTE_NAME = "voice.wav"


class VoiceSampleError(ValueError):
    pass


@dataclass(frozen=True)
class VoiceReport:
    seconds: float
    rms_dbfs: float
    clipped_fraction: float


def load_sample(path: Path) -> np.ndarray:
    """Decode a WAV or MP3 (any rate/channels) to mono float32 at 24 kHz."""
    if not path.is_file():
        raise VoiceSampleError(f"No such file: {path}")
    suffix = path.suffix.lower()
    if suffix == ".wav":
        try:
            with wave.open(str(path), "rb") as w:
                ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
                raw = w.readframes(w.getnframes())
            if width != 2:
                raise VoiceSampleError("WAV must be 16-bit (convert it, or give an MP3).")
            data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
            if ch > 1:
                data = data[: len(data) // ch * ch].reshape(-1, ch).mean(axis=1)
            return resample(data, rate, TARGET_RATE).astype(np.float32)
        except (wave.Error, EOFError):
            pass  # not plain PCM WAV: let ffmpeg try
    elif suffix not in (".mp3", ".m4a", ".flac", ".ogg"):
        raise VoiceSampleError("Give a WAV or MP3 file.")
    if not shutil.which("ffmpeg"):
        raise VoiceSampleError("Reading this file needs ffmpeg. Install it, or give a 16-bit WAV.")
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(TARGET_RATE), "-f", "s16le", "-"],
                       capture_output=True)
    if p.returncode != 0 or not p.stdout:
        raise VoiceSampleError("Could not read that audio file.")
    return np.frombuffer(p.stdout, dtype="<i2").astype(np.float32) / 32768


def check_sample(samples: np.ndarray, rate: int = TARGET_RATE) -> VoiceReport:
    """Reject samples that are too short, too long, too quiet or clipped."""
    seconds = len(samples) / rate
    if seconds < MIN_SECONDS:
        raise VoiceSampleError(f"The sample is {seconds:.1f}s long; it needs at least {MIN_SECONDS:.0f}s of you talking.")
    if seconds > MAX_SECONDS:
        raise VoiceSampleError(f"The sample is {seconds:.0f}s long; keep it under {MAX_SECONDS:.0f}s.")
    rms = float(np.sqrt(np.mean(samples**2))) if len(samples) else 0.0
    rms_db = 20 * np.log10(rms) if rms > 0 else -120.0
    if rms_db < MIN_RMS_DBFS:
        raise VoiceSampleError(f"The sample is too quiet ({rms_db:.0f} dBFS). Record closer to the microphone.")
    clipped = float(np.mean(np.abs(samples) >= CLIP_LEVEL))
    if clipped > MAX_CLIPPED_FRACTION:
        raise VoiceSampleError(f"The sample is clipped ({clipped:.1%} of it is at full volume). Record it again, quieter.")
    return VoiceReport(seconds, rms_db, clipped)


def to_wav_bytes(samples: np.ndarray, rate: int = TARGET_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


class VoiceStore(ABC):
    @abstractmethod
    def put(self, wav_path: Path) -> None: ...


class ModalVolumeStore(VoiceStore):
    """A private Modal volume: only your Modal workspace can read it."""

    def __init__(self, settings: Settings):
        self.s = settings

    def put(self, wav_path: Path) -> None:  # pragma: no cover - needs Modal credentials
        try:
            import modal
        except ImportError as e:
            raise VoiceSampleError('Modal is not installed. Run: pip install -e ".[modal]"') from e
        if self.s.modal_token_id and self.s.modal_token_secret:
            os.environ.setdefault("MODAL_TOKEN_ID", self.s.modal_token_id)
            os.environ.setdefault("MODAL_TOKEN_SECRET", self.s.modal_token_secret)
        vol = modal.Volume.from_name(self.s.voice_volume, create_if_missing=True)
        with vol.batch_upload(force=True) as batch:
            batch.put_file(str(wav_path), "/" + REMOTE_NAME)


def voice_marker(settings: Settings) -> Path:
    """A small local note that a voice sample was uploaded (when, how long). The sample itself is never kept here."""
    return settings.state_dir / "voice.json"


def set_voice(path: Path, store: VoiceStore, marker: Path | None = None) -> VoiceReport:
    samples = load_sample(path)
    report = check_sample(samples)
    with tempfile.TemporaryDirectory() as d:  # converted copy exists only for the upload
        tmp = Path(d) / REMOTE_NAME
        tmp.write_bytes(to_wav_bytes(samples))
        store.put(tmp)
    if marker is not None:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"uploaded_at": time.time(), "seconds": round(report.seconds, 1)}), encoding="utf-8")
    return report
