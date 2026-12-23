"""The audio run: the other speakers are voiced (Kokoro, a different voice per person), mixed into one
stream with captions, and played into the real pipeline (Attend: VAD, Whisper, brain, Chatterbox).

The stream plays in real time (`pace` 1.0), so reply latency is real. Tests use a tiny pace and fakes.
"""

from __future__ import annotations

import asyncio
import dataclasses
import tempfile
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..adapter import MeetingAdapter, SpeechHandle
from ..brain.attend import Attend
from ..brain.llm import LLM
from ..settings import Settings
from ..speech.budget import BudgetExceeded, UsageLog
from ..speech.fake import tone
from ..speech.types import SpeechService
from ..types import BYTES_PER_SAMPLE, SAMPLE_RATE, AudioFrame, Caption, EventBus, JoinMode, Participant, ParticipantEvent, Status, StatusEvent
from .checks import PointResult, ScenarioResult, action_matches, check_replies, update_issues
from .runner import context_around, eval_owner
from .scenario import Scenario

FRAME_S = 0.1
TAIL_S = 6.0  # silence after the script, so the last reply can finish
WARMUP_MINUTES = 3.0  # the GPU is started before a run
KOKORO_VOICES = ["af_heart", "am_adam", "bf_emma", "bm_george", "af_bella", "am_michael", "af_nicole", "bm_lewis"]
KOKORO_LANG = {"en": "a", "hi": "h"}  # Kokoro has no Tamil or Norwegian voice: those lines are read with the English one


# ---- voices ----------------------------------------------------------------------------------

class Voicer(ABC):
    @abstractmethod
    async def synth(self, text: str, voice: int, lang: str) -> bytes:
        """16 kHz mono 16-bit PCM of `text` in voice number `voice` (one per participant)."""


class FakeVoicer(Voicer):
    """Tests: a tone as long as the words would take, a different pitch per voice."""

    async def synth(self, text: str, voice: int, lang: str) -> bytes:
        return tone(int(max(0.5, len(text.split()) / 2.5) * 1000), 300 + 60 * voice)


class KokoroVoicer(Voicer):
    def __init__(self) -> None:
        self._pipes: dict[str, object] = {}
        self.unsupported: set[str] = set()

    def _pipe(self, code: str):
        if code not in self._pipes:
            try:
                from kokoro import KPipeline
            except ImportError as e:
                raise RuntimeError('Kokoro is not installed. Run: pip install -e ".[local]"') from e
            self._pipes[code] = KPipeline(lang_code=code)
        return self._pipes[code]

    async def synth(self, text: str, voice: int, lang: str) -> bytes:
        from ..speech.local import KOKORO_RATE, float_to_pcm16
        from ..wav import resample

        if lang not in KOKORO_LANG:
            self.unsupported.add(lang)
        code = KOKORO_LANG.get(lang, "a")
        name = KOKORO_VOICES[voice % len(KOKORO_VOICES)]
        if code == "h":
            name = "hf_alpha" if voice % 2 == 0 else "hm_omega"

        def run() -> bytes:
            parts = [np.asarray(a, dtype=np.float32) for _, _, a in self._pipe(code)(text, voice=name)]
            audio = np.concatenate(parts) if parts else np.zeros(0, np.float32)
            return float_to_pcm16(resample(audio, KOKORO_RATE, SAMPLE_RATE))

        return await asyncio.to_thread(run)


# ---- the mixed stream ----------------------------------------------------------------------------

@dataclass
class Mix:
    pcm: bytes
    captions: list[Caption]
    spans: list[tuple[float, float]]  # (start, end) in seconds of each script line, in the stream


async def build_mix(scn: Scenario, voicer: Voicer) -> Mix:
    voices = {p: i for i, p in enumerate(scn.participants)}
    clips, spans, captions = [], [], []
    t = 0.0
    for ln in scn.script:
        pcm = await voicer.synth(ln.text, voices[ln.speaker], ln.lang)
        start = max(0.0, t + ln.after)
        end = start + len(pcm) / BYTES_PER_SAMPLE / SAMPLE_RATE
        clips.append((start, pcm))
        spans.append((round(start, 3), round(end, 3)))
        captions.append(Caption(ln.speaker, ln.text, start, end))
        t = end
    total = int(max((e for _, e in spans), default=0) * SAMPLE_RATE) + 1
    mix = np.zeros(total, dtype=np.int32)
    for start, pcm in clips:
        a = np.frombuffer(pcm, dtype="<i2").astype(np.int32)
        i = int(start * SAMPLE_RATE)
        mix[i:i + len(a)] += a
    return Mix(np.clip(mix, -32768, 32767).astype("<i2").tobytes(), captions, spans)


# ---- a fake meeting that plays the mix -------------------------------------------------------------

@dataclass
class Spoken:
    started: float  # loop time
    handle: _Handle | None = None


class _Handle(SpeechHandle):
    def __init__(self) -> None:
        self._stopped = False
        self.stopped_at: float | None = None
        self.started_at = asyncio.get_running_loop().time()
        self.done = asyncio.Event()

    def stop(self) -> None:
        if not self._stopped and not self.done.is_set():
            self._stopped = True
            self.stopped_at = asyncio.get_running_loop().time()

    async def wait(self) -> None:
        await self.done.wait()

    @property
    def stopped(self) -> bool:
        return self._stopped


class ScenarioAdapter(MeetingAdapter):
    """Plays a scenario's mix as a meeting. `pace` is wall seconds per second of audio (1.0 = real time)."""

    def __init__(self, scn: Scenario, mix: Mix, owner_display: str, pace: float = 1.0):
        self.scn, self.mix, self.pace = scn, mix, pace
        self.muted = False
        self.owner_display = owner_display
        self.me = Participant("bot", f"Saras ({scn.owner_name}'s AI assistant)", is_self=True)
        self._frames: EventBus[AudioFrame] = EventBus()
        self._caps: EventBus[Caption] = EventBus()
        self._status: EventBus[StatusEvent] = EventBus()
        self._pevents: EventBus[ParticipantEvent] = EventBus()
        self._people = [self.me, *[Participant(f"p{i}", n) for i, n in enumerate(scn.participants)]]
        if scn.owner_present:
            self._people.append(Participant("owner", scn.owner_name))
        self.handles: list[_Handle] = []
        self.sent_pcm = 0
        self.line_wall: list[float] = []  # loop time at which each line's first sample was sent
        self._task: asyncio.Task | None = None
        self._speak_tasks: list[asyncio.Task] = []

    async def join(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> None:
        self._status.publish(StatusEvent(Status.JOINED))
        self._task = asyncio.create_task(self._play())

    async def _play(self) -> None:
        loop = asyncio.get_running_loop()
        pcm, step = self.mix.pcm, int(FRAME_S * SAMPLE_RATE) * BYTES_PER_SAMPLE
        pending_caps = list(enumerate(self.mix.captions))
        starts_seen = 0
        t0 = loop.time()
        for off in range(0, len(pcm), step):
            sec = off / BYTES_PER_SAMPLE / SAMPLE_RATE
            while starts_seen < len(self.mix.spans) and self.mix.spans[starts_seen][0] <= sec + 1e-6:
                self.line_wall.append(loop.time())
                starts_seen += 1
            while pending_caps and pending_caps[0][1].start <= sec + 1e-6:
                self._caps.publish(pending_caps.pop(0)[1])
            self._frames.publish(AudioFrame(pcm[off:off + step], int(sec * 1000)))
            await asyncio.sleep(max(0.0, t0 + (off + step) / BYTES_PER_SAMPLE / SAMPLE_RATE * self.pace - loop.time()))
        tail_end = len(pcm) // BYTES_PER_SAMPLE / SAMPLE_RATE
        for i in range(int(TAIL_S / FRAME_S)):
            sec = tail_end + i * FRAME_S
            self._frames.publish(AudioFrame(b"\0" * step, int(sec * 1000)))
            await asyncio.sleep(FRAME_S)  # the tail is never sped up: replies need real time to finish
        self._status.publish(StatusEvent(Status.ENDED, "scenario finished"))

    async def leave(self) -> None:
        if self._task:
            self._task.cancel()
        for t in self._speak_tasks:
            t.cancel()
        for bus in (self._frames, self._caps, self._status, self._pevents):
            bus.close()

    def audio_frames(self) -> AsyncIterator[AudioFrame]:
        return self._frames.subscribe()

    def captions(self) -> AsyncIterator[Caption]:
        return self._caps.subscribe()

    def participants(self) -> list[Participant]:
        return list(self._people)

    def participant_events(self) -> AsyncIterator[ParticipantEvent]:
        return self._pevents.subscribe()

    def status_events(self) -> AsyncIterator[StatusEvent]:
        return self._status.subscribe()

    async def send_chat(self, text: str) -> None:
        return None

    async def speak(self, pcm_stream) -> SpeechHandle:
        h = _Handle()
        self.handles.append(h)

        async def consume() -> None:
            try:
                if isinstance(pcm_stream, (bytes, bytearray)):
                    chunks = _aiter([bytes(pcm_stream)])
                elif hasattr(pcm_stream, "__aiter__"):
                    chunks = pcm_stream
                else:
                    chunks = _aiter(list(pcm_stream))
                async for chunk in chunks:
                    if h.stopped:
                        break
                    self.sent_pcm += len(chunk)
                    await asyncio.sleep(len(chunk) / BYTES_PER_SAMPLE / SAMPLE_RATE * self.pace)
            finally:
                h.done.set()

        self._speak_tasks.append(asyncio.create_task(consume()))
        return h


async def _aiter(items):
    for x in items:
        yield x


# ---- running a scenario ------------------------------------------------------------------------------

def attribute(scn: Scenario, mix: Mix, attend: Attend, controls: list[tuple[str, float]], adapter: ScenarioAdapter,
              res: ScenarioResult) -> None:
    """Turn what Saras did (by stream time) into the action at each marked point."""
    said = [s for s in attend.record.said if s.kind not in ("introduction", "acknowledge")]
    ends = [e for _, e in mix.spans]
    owner = eval_owner(scn)
    for i, ln in enumerate(scn.script):
        if not ln.expect:
            continue
        lo = ends[i]
        hi = ends[i + 1] if i + 1 < len(ends) else float("inf")
        got = [s for s in said if lo <= s.at < hi]
        ctl = [k for k, at in controls if lo - 0.5 <= at < hi]
        actual, reply, control, latency = "silent", "", "", None
        if ctl:
            actual, control = "control", ctl[0]
        elif got:
            actual, reply, latency = {"speak": "speak", "chime_in": "chime_in", "defer": "defer"}[got[-1].kind], got[-1].text, got[-1].latency_s
        ok = action_matches(ln.expect, actual, ln.control, control)
        res.points.append(PointResult(i + 1, ln.speaker, ln.text, ln.expect, actual, ok, reply, control, latency, context_around(scn, i)))
        if ln.update:
            res.update_issues += [f"line {i + 1}: {x}" for x in (update_issues(reply, owner.name) if actual == "speak" else ["no update was given"])]
    for i, ln in enumerate(scn.script):
        if not ln.interrupts or i >= len(adapter.line_wall):
            continue
        began = adapter.line_wall[i]
        live = [h for h in adapter.handles if h.started_at <= began < (h.stopped_at or (h.started_at + 3600))]
        for h in live:
            if h.stopped_at is not None:
                res.stop_times.append(round(max(0.0, h.stopped_at - began), 3))
            else:
                res.interruptions_ignored += 1
    check_replies(scn, res, attend.record.said)


async def run_audio(scn: Scenario, settings: Settings, speech: SpeechService, llm: LLM, voicer: Voicer, *, pace: float = 1.0,
                    on_gpu: bool = True, attend_options: dict | None = None) -> ScenarioResult:
    res = ScenarioResult(scn.name, chime_limit=scn.max_chime_ins)
    owner = eval_owner(scn)
    with tempfile.TemporaryDirectory(prefix="saras-eval-") as tmp:
        s = dataclasses.replace(settings, owner=owner, max_chime_ins=scn.max_chime_ins, state_dir=Path(tmp), alone_grace_seconds=3600.0,
                                max_meeting_minutes=max(5.0, scn.audio_seconds / 30 + 5), meeting_cost_cap_usd=100.0)
        mix = await build_mix(scn, voicer)
        adapter = ScenarioAdapter(scn, mix, owner.name, pace)
        attend = Attend(adapter, speech, llm, s, update=scn.update, notes=scn.notes, context=scn.context,
                        meetings_dir=Path(tmp) / "meetings", presence_settle_s=0.2, **(attend_options or {}))
        controls: list[tuple[str, float]] = []
        real_request = attend.live.request

        async def request(kind, who="", source="page"):
            controls.append((kind, attend.clock_s))
            return await real_request(kind, who, source)

        attend.live.request = request  # type: ignore[method-assign]
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        await attend.run("eval://" + scn.name, JoinMode.SIGNED_IN)
        wall = loop.time() - t0
    attribute(scn, mix, attend, controls, adapter, res)
    res.cost_usd, res.requests = attend.cost.usd, attend.cost.requests
    res.gpu_minutes = round(wall / 60, 3) if on_gpu else 0.0
    return res


# ---- the GPU budget ---------------------------------------------------------------------------------------

def estimate_gpu(scenarios: list[Scenario], settings: Settings, pace: float = 1.0) -> tuple[float, float]:
    """(minutes, USD) an audio run would add to this month's GPU use: the scripts plus tails, a margin for replies, and the warm-up."""
    minutes = WARMUP_MINUTES + sum((s.audio_seconds + TAIL_S) * pace * 1.5 for s in scenarios) / 60
    return round(minutes, 1), round(minutes / 60 * settings.gpu_hourly_usd, 2)


def check_audio_budget(scenarios: list[Scenario], settings: Settings, usage: UsageLog | None = None) -> tuple[float, float]:
    """Refuse an audio run that would take the month past the GPU limit (Story 2's `monthly_limit_usd`)."""
    usage = usage or UsageLog.for_settings(settings)
    minutes, usd = estimate_gpu(scenarios, settings)
    used = usage.month_usage()
    if used.estimated_usd + usd > settings.monthly_limit_usd:
        raise BudgetExceeded(
            f"This audio run needs about {minutes:.0f} GPU minutes (~${usd:.2f}); this month's spend so far is ~${used.estimated_usd:.2f} "
            f"of the ${settings.monthly_limit_usd:.2f} limit, so it would pass the limit. Run fewer scenarios with --only, "
            "or raise `speech.monthly_limit_usd` in saras.toml only if you are sure.")
    return minutes, usd
