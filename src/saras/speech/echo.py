"""`saras echo-call`: print `Speaker: words` for every utterance; repeat on "Saras, repeat that".

A throwaway end-to-end check of the speech layer. Deciding when and what to say is Story 3.
"""

from __future__ import annotations

import asyncio
import re
import statistics
import time
from collections import deque
from dataclasses import dataclass, field

from ..adapter import MeetingAdapter
from ..logs import log
from ..session import CallSession
from ..settings import Settings
from ..types import Caption, JoinMode
from .matching import match_speaker
from .types import SpeechSegment, SpeechService, Utterance
from .vad import VadSegmenter, segments

REPEAT = re.compile(r"\bsaras\b\W*(?:please\W+)?repeat\s+(?:that|it)\b", re.I)
CAPTION_KEEP_S = 120.0


@dataclass
class Latency:
    transcript_s: list[float] = field(default_factory=list)  # utterance cut -> transcript
    first_audio_s: list[float] = field(default_factory=list)  # text -> first audio

    @staticmethod
    def _fmt(name: str, xs: list[float]) -> str:
        if not xs:
            return f"{name}: no samples"
        return f"{name}: median {statistics.median(xs):.2f}s, worst {max(xs):.2f}s ({len(xs)} samples)"

    def summary(self) -> str:
        return "\n".join([
            "Latency summary",
            "  " + self._fmt("speech end -> transcript", self.transcript_s),
            "  " + self._fmt("text -> first audio", self.first_audio_s),
        ])


def format_utterance(u: Utterance) -> str:
    return f"{u.speaker}: {u.text}"


class EchoCall:
    def __init__(self, adapter: MeetingAdapter, speech: SpeechService, settings: Settings,
                 segmenter: VadSegmenter | None = None, echo=print, caption_wait: float = 0.3):
        self.adapter, self.speech, self.settings = adapter, speech, settings
        self.segmenter, self.echo, self.caption_wait = segmenter or VadSegmenter(), echo, caption_wait
        self.latency = Latency()
        self.utterances: list[Utterance] = []
        self._captions: deque[Caption] = deque()
        self.session = CallSession(adapter, settings, on_caption=self._on_caption)
        self._speech_handle = None

    def _on_caption(self, cap: Caption) -> None:
        self._captions.append(cap)
        while self._captions and self._captions[0].end < cap.end - CAPTION_KEEP_S:
            self._captions.popleft()

    async def run(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> str:
        frames = self.adapter.audio_frames()  # subscribe before joining
        await self.session.start(url, mode)
        worker = asyncio.create_task(self._listen(frames))
        try:
            reason = await self.session.wait_closed()
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            if not self.session.closed.is_set():
                await self.session.close("echo-call stopped")
        self.echo(self.latency.summary())
        return reason

    async def _listen(self, frames) -> None:
        pending: set[asyncio.Task] = set()
        prev: asyncio.Future | None = None
        async for seg in segments(frames, self.segmenter):
            fut = asyncio.get_running_loop().create_future()
            t = asyncio.create_task(self._handle(seg, prev, fut))
            pending.add(t)
            t.add_done_callback(pending.discard)
            prev = fut
        await asyncio.gather(*pending, return_exceptions=True)

    async def _handle(self, seg: SpeechSegment, prev: asyncio.Future | None, done: asyncio.Future) -> None:
        cut = time.monotonic()
        try:
            try:
                tr = await self.speech.transcribe(seg.pcm)
            except Exception as e:
                log.warning("transcription failed: %s", e)
                return
            self.latency.transcript_s.append(time.monotonic() - cut)
            if not tr.text.strip():
                return
            await asyncio.sleep(self.caption_wait)  # captions trail the audio a little
            u = Utterance(match_speaker(seg.start, seg.end, list(self._captions)), tr.text.strip(),
                          tr.language, seg.start, seg.end)
            if prev is not None:
                await asyncio.wait({prev})
            self.utterances.append(u)
            self.echo(format_utterance(u))
            log.info("utterance %.1f-%.1fs lang=%s speaker=%s chars=%d", u.start, u.end, u.language, u.speaker, len(u.text))
            if REPEAT.search(u.text):
                await self._repeat()
        finally:
            done.set_result(None)

    async def _repeat(self) -> None:
        earlier = [u for u in self.utterances[:-1] if not REPEAT.search(u.text)]
        if not earlier:
            return
        await self.say(earlier[-1].text)

    async def say(self, text: str) -> None:
        """Speak into the call; playback starts with the first sentence."""
        if self._speech_handle is not None:
            self._speech_handle.stop()
        t0 = time.monotonic()

        async def stream():
            first = True
            async for chunk in self.speech.speak(text):
                if first:
                    self.latency.first_audio_s.append(time.monotonic() - t0)
                    first = False
                yield chunk

        self._speech_handle = await self.session.say(stream())
        await self._speech_handle.wait()


async def run_echo_call(settings: Settings, adapter: MeetingAdapter, speech: SpeechService, url: str,
                        mode: JoinMode, echo=print) -> EchoCall:
    call = EchoCall(adapter, speech, settings, echo=echo)
    try:
        await call.run(url, mode)
    finally:
        await speech.close()
    return call
