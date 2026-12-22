"""`saras attend`: meeting audio and captions -> VAD and transcription -> brain -> speech -> meeting audio.

Built on Story 1's adapter (audio, captions, `speak()`/`stop()`) and Story 2's speech service and VAD.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from pathlib import Path

from ..adapter import MeetingAdapter
from ..logs import log
from ..session import CallSession
from ..settings import Settings
from ..speech.echo import CAPTION_KEEP_S
from ..speech.matching import match_speaker
from ..speech.types import SpeechSegment, SpeechService, Utterance
from ..speech.vad import VadSegmenter, segments
from ..types import AudioFrame, Caption, JoinMode
from .brain import Brain
from .cost import CostTracker, MeteredLLM
from .engine import Attendant
from .guards import ChimeGuard, CommitmentChecker
from .llm import LLM
from .record import MeetingRecord


def read_text(path: Path | str | None) -> str:
    """A plain text file; a missing file is just empty."""
    if path and Path(path).is_file():
        return Path(path).read_text()
    return ""


class Attend:
    def __init__(self, adapter: MeetingAdapter, speech: SpeechService, llm: LLM, settings: Settings,
                 update: str = "", notes: str = "", context: str = "", segmenter: VadSegmenter | None = None,
                 meetings_dir: Path | None = None, caption_wait: float = 0.3, **engine_options):
        self.adapter, self.speech, self.settings = adapter, speech, settings
        self.segmenter = segmenter or VadSegmenter()
        self.caption_wait = caption_wait
        self.meetings_dir = meetings_dir or settings.state_dir / "meetings"
        self.record = MeetingRecord(owner=settings.owner.name)
        self.cost = CostTracker(settings.meeting_cost_cap_usd, settings.gemini_input_usd_per_mtok,
                                settings.gemini_output_usd_per_mtok)
        self.llm = MeteredLLM(llm, self.cost)
        self.clock_s = 0.0
        self._captions: deque[Caption] = deque()
        self.session = CallSession(adapter, settings, on_caption=self._on_caption)
        self.attendant = Attendant(
            Brain(self.llm, settings.owner, update, notes, context=context), CommitmentChecker(self.llm), self.record, settings.owner,
            self._say, self.cost, ChimeGuard(settings.max_chime_ins),
            self_names={settings.owner.bot_display_name}, update=update, clock=lambda: self.clock_s, **engine_options)
        self.record_path: Path | None = None

    def _on_caption(self, cap: Caption) -> None:
        self._captions.append(cap)
        while self._captions and self._captions[0].end < cap.end - CAPTION_KEEP_S:
            self._captions.popleft()
        self.attendant.on_caption(cap)

    async def _say(self, text: str, on_first_audio):
        async def stream():
            first = True
            async for chunk in self.speech.speak(text):
                if first:
                    on_first_audio()
                    first = False
                yield chunk

        return await self.session.say(stream())

    async def run(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> MeetingRecord:
        self.record.url = url
        frames = self._timed(self.adapter.audio_frames())  # subscribe before joining
        workers: list[asyncio.Task] = []
        reason = "did not start"
        try:
            await self.session.start(url, mode)
            workers = [asyncio.create_task(self._listen(frames)), asyncio.create_task(self._introduce())]
            reason = await self.session.wait_closed()
        finally:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            await self.attendant.shutdown()
            if not self.session.closed.is_set():
                await self.session.close("attend stopped")
                reason = self.session.end_reason
            self.record.finish(reason)
            self.record.cost = self.cost.summary()
            self.record.cost_cap_reached = self.record.cost_cap_reached or self.cost.capped
            self.record_path = self.record.save(self.meetings_dir)
            log.info("meeting record saved to %s", self.record_path)
            await self.speech.close()
            await self.llm.close()
        return self.record

    async def _introduce(self) -> None:
        await self.session.joined.wait()
        await self.attendant.introduce()

    async def _timed(self, frames):
        async for f in frames:
            self.clock_s = f.timestamp_ms / 1000 + f.duration_ms / 1000
            yield f

    async def _listen(self, frames) -> None:
        pending: set[asyncio.Task] = set()
        prev: asyncio.Future | None = None
        async for seg in segments(frames, self.segmenter):
            fut = asyncio.get_running_loop().create_future()
            t = asyncio.create_task(self._handle(seg, prev, fut, asyncio.get_running_loop().time()))
            pending.add(t)
            t.add_done_callback(pending.discard)
            prev = fut
        await asyncio.gather(*pending, return_exceptions=True)

    async def _handle(self, seg: SpeechSegment, prev: asyncio.Future | None, done: asyncio.Future, cut: float) -> None:
        try:
            try:
                tr = await self.speech.transcribe(seg.pcm)
            except Exception as e:
                log.warning("transcription failed: %s", e)
                return
            if not tr.text.strip():
                return
            await asyncio.sleep(self.caption_wait)  # captions trail the audio a little
            u = Utterance(match_speaker(seg.start, seg.end, list(self._captions)), tr.text.strip(),
                          tr.language, seg.start, seg.end)
            if prev is not None:
                await asyncio.wait({prev})
            log.info("utterance %.1f-%.1fs lang=%s speaker=%s chars=%d", u.start, u.end, u.language, u.speaker, len(u.text))
            self.attendant.on_utterance(u, ended_at=cut)
        finally:
            done.set_result(None)
