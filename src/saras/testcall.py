"""`saras test-call`: join, print who speaks, record some audio, play a WAV back, leave."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from .adapter import MeetingAdapter
from .session import CallSession, format_caption
from .settings import Settings
from .types import BYTES_PER_SAMPLE, SAMPLE_RATE, JoinMode
from .wav import beep, read_wav_16k_mono, write_wav


@dataclass
class TestCallResult:
    __test__ = False
    recorded_seconds: float
    recording: Path
    captions: int
    spoke_seconds: float
    end_reason: str


async def run_test_call(
    settings: Settings,
    adapter: MeetingAdapter,
    url: str,
    mode: JoinMode,
    seconds: float = 30,
    wav: Path | None = None,
    out: Path | None = None,
    echo=print,
) -> TestCallResult:
    out = out or settings.recordings_dir / "test-call.wav"
    pcm_out = read_wav_16k_mono(wav) if wav else beep()
    n_captions = 0

    def on_caption(cap):
        nonlocal n_captions
        n_captions += 1
        echo(format_caption(cap))

    session = CallSession(adapter, settings, on_caption=on_caption)
    frames = adapter.audio_frames()  # subscribe before joining
    recorded = bytearray()
    target = int(seconds * SAMPLE_RATE * BYTES_PER_SAMPLE)

    async def record() -> None:
        async for f in frames:
            recorded.extend(f.pcm)
            if len(recorded) >= target:
                return

    echo(f"Joining {url} ({mode.value})...")
    await session.start(url, mode)
    rec_task = asyncio.create_task(record())
    try:
        await session.wait_joined(settings.join_timeout_seconds)
        echo("Joined. Recording...")
        # stop recording when enough audio arrived, or the call ends
        closed = asyncio.create_task(session.closed.wait())
        await asyncio.wait({rec_task, closed}, timeout=seconds * 3 + 30, return_when=asyncio.FIRST_COMPLETED)
        closed.cancel()
        spoke = 0.0
        if not session.closed.is_set():
            echo("Playing a WAV into the call...")
            handle = await session.say(pcm_out)
            await handle.wait()
            spoke = len(pcm_out) / SAMPLE_RATE / BYTES_PER_SAMPLE
        if not session.closed.is_set():
            await session.close("test-call finished")
    finally:
        rec_task.cancel()
        if not session.closed.is_set():
            await session.close("test-call aborted")
    write_wav(out, bytes(recorded[:target]))
    secs = len(recorded[:target]) / SAMPLE_RATE / BYTES_PER_SAMPLE
    echo(f"Saved {secs:.1f}s of meeting audio to {out}")
    return TestCallResult(secs, out, n_captions, spoke, session.end_reason)
