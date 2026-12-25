"""A simulated Google Meet call with the timing problems of the real one, for demo rehearsals
(`saras demo --rehearse`) and the end-to-end tests.

What it reproduces (all seen in real runs):
- Meet's captions arrive late (about 1-2.5 s after the words), stamped with the real time.
- Attendee's audio clock drifts behind the real time (dropped frames on a busy machine).
- Saras's own voice comes back in the mixed audio, with its own captions.
- People start talking soon after Saras stops.

Every line of speech is a tone at its own frequency; the fake speech service "transcribes" by finding the
frequency, so transcription is exact and only the timing logic is under test.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

import numpy as np

from .adapter import MeetingAdapter, PcmSource, SpeechHandle
from .speech.sentences import split_sentences
from .speech.types import SpeechService, Transcription
from .types import AudioFrame, Caption, ChatMessage, JoinMode, Participant, ParticipantEvent, Status, StatusEvent

RATE = 16000
CHUNK_S = 0.1
SARAS_FREQ = 260.0


def _tone(seconds: float, freq: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return 0.3 * np.sin(2 * np.pi * freq * t)


class Bus:
    def __init__(self):
        self.queues: list[asyncio.Queue] = []

    def publish(self, item) -> None:
        for q in self.queues:
            q.put_nowait(item)

    async def items(self):
        q: asyncio.Queue = asyncio.Queue()
        self.queues.append(q)
        while True:
            item = await q.get()
            if item is None:
                return
            yield item


class Lines:
    """Text <-> tone frequency."""

    def __init__(self):
        self.by_freq: dict[float, str] = {}

    def freq(self, text: str) -> float:
        for f, t in self.by_freq.items():
            if t == text:
                return f
        f = 400.0 + 37.0 * len(self.by_freq)
        self.by_freq[f] = text
        return f

    def text(self, pcm: bytes) -> str:
        a = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        if len(a) < 1600:
            return ""
        spec = np.abs(np.fft.rfft(a * np.hanning(len(a))))
        f = np.fft.rfftfreq(len(a), 1 / RATE)[int(np.argmax(spec))]
        if abs(f - SARAS_FREQ) < 12:
            return "(Saras's own voice)"
        best = min(self.by_freq, key=lambda k: abs(k - f), default=None)
        return self.by_freq[best] if best is not None and abs(best - f) < 15 else ""


class SimSpeech(SpeechService):
    """Exact transcription by tone; Saras's speech is a tone 60 ms per character (capped), like a real voice."""

    def __init__(self, lines: Lines, transcribe_s: float = 0.4, mishear: dict[str, str] | None = None):
        self.lines, self.transcribe_s = lines, transcribe_s
        self.mishear = mishear or {}  # e.g. {"Saras": "Sarah's"}: how real speech recognition gets names wrong
        self.spoken: list[str] = []
        self.prompt = ""
        self.on_speak = None  # rehearsals print what Saras says

    async def transcribe(self, pcm: bytes, **_) -> Transcription:
        await asyncio.sleep(self.transcribe_s)
        text = self.lines.text(pcm)
        for right, wrong in self.mishear.items():
            text = text.replace(right, wrong)
        return Transcription(text, "en")

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        self.spoken.append(text)
        if self.on_speak:
            self.on_speak(text)
        for sentence in split_sentences(text):
            await asyncio.sleep(0.15)  # making the audio
            secs = min(4.0, max(0.6, 0.06 * len(sentence)))
            yield (_tone(secs, SARAS_FREQ) * 32767).astype("<i2").tobytes()


class _Handle(SpeechHandle):
    def __init__(self):
        self._stopped = False
        self.done = asyncio.Event()

    def stop(self) -> None:
        self._stopped = True

    async def wait(self) -> None:
        await self.done.wait()

    @property
    def stopped(self) -> bool:
        return self._stopped


class SimMeeting(MeetingAdapter):
    def __init__(self, saras_name: str, owner_name: str, others: list[str], lines: Lines,
                 caption_delay: float = 1.8, audio_drift_s: float = -20.0, audio_delay_s: float = 0.0):
        self.saras_name, self.owner_name, self.others = saras_name, owner_name, others
        self.lines, self.caption_delay, self.drift = lines, caption_delay, audio_drift_s
        self.audio_delay = audio_delay_s  # the mixed audio reaches Saras this much late (Attendee, network)
        self._status, self._captions, self._pevents = Bus(), Bus(), Bus()
        self._frames: asyncio.Queue[AudioFrame] = asyncio.Queue()
        self._sources: list[list] = []  # [samples, position]
        self._pump: asyncio.Task | None = None
        self._caption_tasks: set[asyncio.Task] = set()
        self.joined = False
        self.left = False
        self.chats: list[str] = []

    # ---- MeetingAdapter ----------------------------------------------------------------------------------
    async def join(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> None:
        async def go():
            await asyncio.sleep(0.05)
            self.joined = True
            self._pump = asyncio.create_task(self._run_pump())
            self._status.publish(StatusEvent(Status.JOINED))
        asyncio.ensure_future(go())

    async def leave(self) -> None:
        self.left = True
        if self._pump:
            self._pump.cancel()
        for t in self._caption_tasks:
            t.cancel()
        self._status.publish(StatusEvent(Status.ENDED, "left"))
        self._frames.put_nowait(None)  # type: ignore[arg-type]

    async def _frame_iter(self):
        while True:
            f = await self._frames.get()
            if f is None:
                return
            yield f

    def audio_frames(self) -> AsyncIterator[AudioFrame]:
        return self._frame_iter()

    def captions(self) -> AsyncIterator[Caption]:
        return self._captions.items()

    def participants(self) -> list[Participant]:
        return [Participant("u-saras", self.saras_name, True), Participant("u-owner", self.owner_name, False),
                *[Participant(f"u-{n}", n, False) for n in self.others]]

    def participant_events(self) -> AsyncIterator[ParticipantEvent]:
        return self._pevents.items()

    def status_events(self) -> AsyncIterator[StatusEvent]:
        return self._status.items()

    async def speak(self, pcm_stream: PcmSource) -> SpeechHandle:
        h = _Handle()

        async def play():
            start = time.time()
            try:
                chunks = pcm_stream if not isinstance(pcm_stream, (bytes, bytearray)) else [pcm_stream]
                if hasattr(chunks, "__aiter__"):
                    async for c in chunks:
                        if h.stopped:
                            break
                        await self._play(np.frombuffer(c, dtype="<i2").astype(np.float32) / 32767, h)
                else:
                    for c in chunks:
                        if h.stopped:
                            break
                        await self._play(np.frombuffer(c, dtype="<i2").astype(np.float32) / 32767, h)
            finally:
                self._caption_later(self.saras_name, "(Saras's own voice)", start, time.time())
                h.done.set()
        asyncio.ensure_future(play())
        return h

    async def send_chat(self, text: str) -> None:
        self.chats.append(text)

    def chat_messages(self) -> AsyncIterator[ChatMessage]:
        async def nothing():
            return
            yield  # pragma: no cover
        return nothing()

    # ---- the simulation -----------------------------------------------------------------------------------
    async def say_line(self, speaker: str, text: str) -> None:
        """Someone (a teammate or the owner) says `text`: plays it, then their caption arrives late."""
        start = time.time()
        await self._play(_tone(min(4.0, max(0.8, 0.05 * len(text))), self.lines.freq(text)))
        self._caption_later(speaker, text, start, time.time())

    async def _play(self, samples: np.ndarray, handle: _Handle | None = None) -> None:
        src = [samples, 0]
        self._sources.append(src)
        while src[1] < len(samples) and not (handle and handle.stopped):
            await asyncio.sleep(0.02)
        if src in self._sources:
            self._sources.remove(src)

    def _caption_later(self, speaker: str, text: str, start: float, end: float) -> None:
        async def later():
            await asyncio.sleep(self.caption_delay)
            self._captions.publish(Caption(speaker, text, start, end))
        t = asyncio.ensure_future(later())
        self._caption_tasks.add(t)
        t.add_done_callback(self._caption_tasks.discard)

    async def _run_pump(self) -> None:
        n = int(CHUNK_S * RATE)
        next_t = time.monotonic()
        while not self.left:
            mix = np.zeros(n, dtype=np.float32)
            for src in list(self._sources):
                samples, pos = src
                part = samples[pos:pos + n]
                mix[:len(part)] += part
                src[1] = pos + n
            # a little noise, so silence is not digital zero
            mix += np.random.default_rng().normal(0, 0.002, n).astype(np.float32)
            pcm = (np.clip(mix, -1, 1) * 32767).astype("<i2").tobytes()
            ts = int((time.time() + self.drift) * 1000)  # Attendee's audio clock, drifted
            frame = AudioFrame(pcm, ts)
            if self.audio_delay:
                asyncio.get_running_loop().call_later(self.audio_delay, self._frames.put_nowait, frame)
            else:
                self._frames.put_nowait(frame)
            next_t += CHUNK_S
            await asyncio.sleep(max(0.0, next_t - time.monotonic()))


class SimActor:
    """A teammate in the simulated call: its `voice` chunks are the line's text."""

    def __init__(self, meeting: SimMeeting, name: str):
        self.meeting, self.name = meeting, name

    async def speak(self, chunks):
        text = chunks[0].decode()
        done = asyncio.ensure_future(self.meeting.say_line(self.name, text))

        class _H:
            async def wait(self):
                await done
        return _H()
