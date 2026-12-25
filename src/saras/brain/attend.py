"""`saras attend`: meeting audio and captions -> VAD and transcription -> brain -> speech -> meeting audio.

Built on Story 1's adapter (audio, captions, `speak()`/`stop()`) and Story 2's speech service and VAD.
"""

from __future__ import annotations

import asyncio
import dataclasses
import collections
import os
import time
from collections import deque
from pathlib import Path

from ..adapter import MeetingAdapter
from ..auto.presence import PresenceWatcher
from ..logs import log
from ..session import CallSession
from ..settings import Settings
from ..speech.echo import CAPTION_KEEP_S
from ..speech.matching import UNKNOWN, match_speaker
from ..speech.types import SpeechSegment, SpeechService, Utterance
from ..speech.vad import VadSegmenter, segments
from ..types import AudioFrame, Caption, JoinMode
from .brain import Brain
from .cost import CostTracker, MeteredLLM
from ..live import LiveControl, parse_chat_command, parse_spoken_command
from .engine import Attendant, introduction
from .guards import ChimeGuard, CommitmentChecker, deferral
from .quick import naturalize
from .llm import LLM
from .record import MeetingRecord


def read_text(path: Path | str | None) -> str:
    """A plain text file; a missing file is just empty."""
    if path and Path(path).is_file():
        return Path(path).read_text(encoding="utf-8")
    return ""


ECHO_S = 1.5  # Saras's voice comes back through Meet this much later, at most


class Attend:
    def __init__(self, adapter: MeetingAdapter, speech: SpeechService, llm: LLM, settings: Settings,
                 update: str = "", notes: str = "", context: str = "", segmenter: VadSegmenter | None = None,
                 meetings_dir: Path | None = None, caption_wait: float = 0.3, presence_settle_s: float = 0.0,
                 presence_interval_s: float = 0.25, title: str = "", force_notetaker: bool = False,
                 speak_anyway: bool = False,
                 **engine_options):
        self.adapter, self.speech, self.settings = adapter, speech, settings
        self.segmenter = segmenter or VadSegmenter()
        self.segmenter.on_pause = self._on_pause
        self._early: dict[int, asyncio.Future] = {}
        self._relabels: set[asyncio.Task] = set()
        self._recent: collections.deque = collections.deque(maxlen=6)  # (wall time it ended, text) of recent lines
        self.router = None  # quick answers: set below once the update is known
        self.caption_wait = caption_wait
        self.meetings_dir = meetings_dir or settings.state_dir / "meetings"
        self.record = MeetingRecord(owner=settings.owner.name, title=title)
        self.presence_settle_s = presence_settle_s
        self.force_notetaker = force_notetaker  # the owner chose notetaker-only for this meeting
        self.watcher = PresenceWatcher(adapter, settings.owner, self._on_presence, presence_interval_s)
        if speak_anyway:  # for testing with the owner in the call: never switch to silent notetaker
            self.watcher.check = lambda: False  # type: ignore[method-assign]
        self.cost = CostTracker(settings.meeting_cost_cap_usd, settings.gemini_input_usd_per_mtok,
                                settings.gemini_output_usd_per_mtok)
        self.llm = MeteredLLM(llm, self.cost)
        self.clock_s = 0.0
        self._captions: deque[Caption] = deque()
        self.session = CallSession(adapter, settings, on_caption=self._on_caption, announce=False)
        self.attendant = Attendant(
            Brain(self.llm, settings.owner, update, notes, context=context), CommitmentChecker(self.llm), self.record, settings.owner,
            self._say, self.cost, ChimeGuard(settings.max_chime_ins),
            self_names={settings.owner.bot_display_name}, update=update, clock=lambda: self.clock_s,
            on_control=self._spoken_control, **engine_options)
        self.live = LiveControl(self)
        if settings.quick_answers:
            from ..work.update import CANCELLED_UPDATE
            from .quick import Router, from_update
            self.quick_answers = from_update(update, CANCELLED_UPDATE)
            self.attendant.quick_answers = self.quick_answers
            self.router = Router(settings.owner, self.quick_answers, acknowledge=settings.quick_acknowledge)
        else:
            self.quick_answers = None
        self.record_path: Path | None = None
        self._introduce_task: asyncio.Task | None = None
        # Lines Saras says word for word, voiced once ahead of time: "I'll pass that to ..." then plays at once.
        self._voice_cache: dict[str, list[bytes]] = {}
        self._prefetch_task: asyncio.Task | None = None

    def _on_caption(self, cap: Caption) -> None:
        self._captions.append(cap)
        while self._captions and self._captions[0].end < cap.end - CAPTION_KEEP_S:
            self._captions.popleft()
        self.attendant.on_caption(cap)

    def refresh(self, update: str | None = None, context: str | None = None) -> None:
        """New update or notes during the meeting (`saras note`, `saras prepare`): use them from now on."""
        if update is not None and update != self.attendant.update:
            self.attendant.update = update
            self.attendant.brain.update = update
            if self.router is not None:
                from ..work.update import CANCELLED_UPDATE
                from .quick import from_update
                plain = from_update(update, CANCELLED_UPDATE)
                self.quick_answers = plain
                self.attendant.quick_answers = plain
                self.router.answers = plain
                if self._prefetch_task is not None:  # standing in already: make and voice the new clips now
                    async def again():
                        await self._use_answers(await naturalize(self.attendant.brain.llm, self.settings.owner.name, plain))
                    self._prefetch_task = asyncio.create_task(again())
            self.attendant.update_given = False  # a new update can be given again
            log.info("update changed during the meeting: Saras uses the new one from now on")
        if context is not None and context != self.attendant.brain.context:
            self.attendant.brain.context = context
            log.info("notes or work context changed during the meeting: Saras uses them from now on")

    def _prefetch_fixed_lines(self) -> None:
        if self._prefetch_task is None:
            self._prefetch_task = asyncio.create_task(self._prepare_lines())

    async def _prepare_lines(self) -> None:
        """Voice ahead the lines Saras says word for word; the update in words a person would use."""
        first = [introduction(self.settings.owner)] if not self.attendant._intro_spoken else []
        first.append(deferral(self.settings.owner))
        if self.router is not None and self.router.acknowledge:
            first.append(self.attendant.acknowledgement)
        await self._prefetch(first)
        if self.router is not None:
            await self._use_answers(await naturalize(self.attendant.brain.llm, self.settings.owner.name, self.quick_answers))

    async def _use_answers(self, answers) -> None:
        self.quick_answers = answers
        self.attendant.quick_answers = answers
        self.router.answers = answers
        await self._prefetch([t for t in answers.lines() if t not in self._voice_cache])

    async def _prefetch(self, lines: list[str]) -> None:
        for line in lines:
            try:
                chunks = [c async for c in self.speech.speak(line)]
            except Exception as e:  # only an optimisation: the line is voiced live instead
                log.info("could not voice %r ahead of time: %s", line, e)
                continue
            if chunks:
                self._voice_cache[line] = chunks

    async def _cached(self, chunks: list[bytes]):
        for c in chunks:
            yield c

    async def _say(self, text: str, on_first_audio):
        async def stream():
            first = True
            cached = self._voice_cache.get(text)
            async for chunk in (self._cached(cached) if cached else self.speech.speak(text)):
                if first:
                    on_first_audio()
                    first = False
                yield chunk

        return await self.session.say(stream())

    async def run(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> MeetingRecord:
        self.record.url = url
        frames = self._timed(self.adapter.audio_frames())  # subscribe before joining
        chat = self.adapter.chat_messages()
        workers: list[asyncio.Task] = []
        reason = "did not start"
        try:
            # Until Saras has seen who is in the meeting it stays silent: the owner may already be there.
            self.adapter.muted = True
            await self.attendant.set_notetaker(True)
            await self.session.start(url, mode)
            workers = [asyncio.create_task(self._listen(frames)), asyncio.create_task(self._open()),
                       asyncio.create_task(self._read_chat(chat))]
            reason = await self.session.wait_closed()
        finally:
            for w in [*workers, self._introduce_task, self._prefetch_task]:
                if w:
                    w.cancel()
            await asyncio.gather(*workers, *[t for t in (self._introduce_task, self._prefetch_task) if t], return_exceptions=True)
            await self.attendant.shutdown()
            if self.live.paused:  # closed while paused: end the gap here
                if self.record.pauses and self.record.pauses[-1]["end"] is None:
                    self.record.pauses[-1]["end"] = round(self.clock_s, 1)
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

    async def _open(self) -> None:
        """Once joined: see whether the owner is here, say hello in the chat, then watch for them coming and going."""
        await self.session.joined.wait()
        await asyncio.sleep(self.presence_settle_s)  # let the participant list fill in
        self.watcher.present = self.watcher.check()
        owner = self.settings.owner.name
        if self.force_notetaker:
            await self.attendant.set_notetaker(True)
            await self.session.chat(f"Saras is just taking notes for {owner} in this meeting.")
        elif self.watcher.present:
            await self._set_notetaker(True, f"{owner} is here, so Saras is just taking notes.")
        else:  # nobody to stand in front of: now Saras may speak
            await self.attendant.set_notetaker(False)
            self.apply_mute()
            self._prefetch_fixed_lines()
            await self.session.chat(self.settings.owner.announcement)
        watching = asyncio.create_task(self.watcher.run())
        try:
            await self.attendant.introduce()  # does nothing in notetaker mode
            await watching
        finally:
            watching.cancel()

    def apply_mute(self) -> None:
        """Muted whenever Saras is a notetaker (owner there, or notetaker-only chosen) or paused."""
        self.adapter.muted = self.attendant.notetaker or self.force_notetaker or self.live.paused

    async def _on_presence(self, present: bool) -> None:
        owner = self.settings.owner.name
        if self.force_notetaker:
            return
        if present:
            await self._set_notetaker(True, f"{owner} is here, so Saras is just taking notes.")
        else:
            await self._set_notetaker(False, f"{owner} has left, so Saras is standing in again.")
            self._prefetch_fixed_lines()
            self._introduce_task = asyncio.create_task(self.attendant.introduce())

    async def _set_notetaker(self, on: bool, chat_line: str) -> None:
        """The owner is here (notetaker: never speaks) or has gone (stand-in again). The adapter is muted before anything else."""
        self.adapter.muted = on or self.live.paused
        await self.attendant.set_notetaker(on)
        if not self.live.notes_stopped:
            self.record.presence.append({"at": round(self.clock_s, 1), "owner_present": on})
        log.info("owner %s: Saras is %s", "present" if on else "absent", "a silent notetaker" if on else "standing in")
        await self.session.chat(chat_line)

    async def _read_chat(self, messages) -> None:
        """Chat commands: `saras pause`, `saras resume`, `saras stop notes`, `saras leave`. The live service decides who may."""
        async for m in messages:
            kind = parse_chat_command(m.text)
            if kind:
                await self.live.request(kind, m.sender, "chat")

    async def _spoken_control(self, kind: str, who: str) -> None:
        await self.live.request(kind, who, "voice")

    async def _timed(self, frames):
        async for f in frames:
            self.clock_s = f.timestamp_ms / 1000 + f.duration_ms / 1000
            yield f

    async def _listen(self, frames) -> None:
        pending: set[asyncio.Task] = set()
        prev: asyncio.Future | None = None
        async for seg in segments(frames, self.segmenter):
            fut = asyncio.get_running_loop().create_future()
            t = asyncio.create_task(self._handle(seg, prev, fut, asyncio.get_running_loop().time(), time.time()))
            pending.add(t)
            t.add_done_callback(pending.discard)
            prev = fut
        await asyncio.gather(*pending, return_exceptions=True)

    def _set_name_prompt(self) -> None:
        """Tell Whisper which names to expect (the owner and everyone in the call): helps with accents."""
        if hasattr(self.speech, "prompt"):
            from ..speech.hints import name_prompt
            o = self.settings.owner
            self.speech.prompt = name_prompt([o.name, *o.display_names], self._others())

    def _on_pause(self, early_id: int, pcm: bytes) -> None:
        """The speaker paused: start transcribing now, while the segmenter waits to be sure the turn is over."""
        self._set_name_prompt()
        fut = asyncio.ensure_future(self.speech.transcribe(pcm))
        fut.add_done_callback(lambda f: f.cancelled() or f.exception())  # an unused one may fail: never "never retrieved"
        self._early[early_id] = fut
        for k in [k for k in self._early if k < early_id - 20]:  # keep only recent ones
            self._early.pop(k).cancel()

    async def _transcribe(self, seg: SpeechSegment):
        early = self._early.pop(seg.early, None) if seg.early is not None else None
        if early is not None:
            return await early
        self._set_name_prompt()
        return await self.speech.transcribe(seg.pcm)

    def _others(self) -> list[str]:
        try:
            return [p.name for p in self.adapter.participants() if not p.is_self]
        except Exception:
            return []

    def _wall_span(self, seg: SpeechSegment, wall_cut: float) -> tuple[float, float]:
        """When this speech happened by the computer's clock. On a busy computer Attendee drops audio, so the
        audio's own clock falls behind; Meet's captions are stamped with the real time."""
        from ..speech.vad import WINDOW_S
        sg = self.segmenter
        tail = max(0, getattr(sg, "end_windows", 13) - getattr(sg, "pad_windows", 3)) * WINDOW_S
        end = wall_cut - tail
        return end - (seg.end - seg.start), end

    def _own_voice(self, wall: tuple[float, float]) -> bool:
        """Saras's own voice comes back in the mixed audio. Saras knows exactly when it spoke, so a line that
        falls mostly within its own speaking time (plus the trip through Meet) is its own: no caption needed."""
        att = self.attendant
        spans = list(att.spoken_spans)
        if att._speaking:
            spans.append((att._speak_wall, time.time() + 1.0))
        dur = max(0.1, wall[1] - wall[0])
        for start, end in spans:
            overlap = min(wall[1], end + ECHO_S) - max(wall[0], start)
            if overlap >= 0.5 * dur:
                return True
        return False

    def _speaker(self, seg: SpeechSegment, wall: tuple[float, float] | None) -> str:
        """Who said this line, decided at once. Meet's captions arrive a second or two after the words, so
        the decision never waits for them: Saras's own voice is known from its own speaking times, and
        anyone else is named only by a caption that started during this line (else "Unknown" for now;
        _relabel fills the name in when the caption arrives)."""
        caps = list(self._captions)
        if wall is None or not (caps and caps[-1].start > 1e9):  # no real-time captions: the audio clock
            if wall is not None and self._own_voice(wall):
                return self.settings.owner.bot_display_name
            return match_speaker(seg.start, seg.end, caps)
        if self._own_voice(wall):
            return self.settings.owner.bot_display_name
        lo, hi = wall
        started_here = [c for c in caps if not self.attendant.is_self(c.speaker) and lo - 0.6 <= c.start <= hi]
        if started_here:
            return min(started_here, key=lambda c: abs(c.start - lo)).speaker
        return UNKNOWN

    async def _relabel(self, u: Utterance, wall: tuple[float, float], wait_s: float = 4.0) -> None:
        """Put the right name on a line once its caption arrives (for the transcript and the briefing)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + wait_s
        while loop.time() < end:
            await asyncio.sleep(0.3)
            lo, hi = wall
            # the audio can reach Saras a little late, so allow captions that started up to 1.5 s earlier
            found = [c for c in list(self._captions) if not self.attendant.is_self(c.speaker) and lo - 1.5 <= c.start <= hi]
            if found:
                name = min(found, key=lambda c: abs(c.start - lo)).speaker
                for i, x in enumerate(self.record.transcript):
                    if x is u:
                        self.record.transcript[i] = dataclasses.replace(u, speaker=name)
                for entries in (self.record.deferred, self.record.requests):
                    for i, e in enumerate(entries):
                        if e.speaker == UNKNOWN and u.text in e.item:
                            entries[i] = dataclasses.replace(e, speaker=name) if dataclasses.is_dataclass(e) else e
                return

    def _route_text(self, text: str, wall: tuple[float, float] | None) -> str:
        """This line plus the pieces just before it: a pause can split "Is anything blocking" from "Ada?"."""
        if wall is None:
            return text
        recent = [t for end, t in self._recent if end >= wall[0] - 1.5]
        return " ".join([*recent, text])

    async def _handle(self, seg: SpeechSegment, prev: asyncio.Future | None, done: asyncio.Future, cut: float,
                      wall_cut: float | None = None) -> None:
        try:
            t0 = asyncio.get_running_loop().time()
            try:
                tr = await self._transcribe(seg)
            except Exception as e:
                log.warning("transcription failed: %s", e)
                return
            if not tr.text.strip():
                return
            text = tr.text.strip()
            stt_s = asyncio.get_running_loop().time() - t0
            wall = self._wall_span(seg, wall_cut) if wall_cut is not None else None
            # Answer at once from what is ready, before waiting for captions or for earlier lines: only when
            # Saras is not talking and this is not the tail of its own voice.
            answered = acked = kind_known = False
            if (self.router is not None
                    and self.attendant.can_answer_now() and not parse_spoken_command(text)):
                kind = self.router.route(self._route_text(text, wall), self._others())
                if kind:
                    kind_known = True
                    who = self._speaker(seg, wall)
                    if not self.attendant.is_self(who):
                        answered = self.attendant.quick(kind, text, who, cut)
                        acked = kind == "acknowledge"
            await asyncio.sleep(self.caption_wait)  # captions trail the audio a little
            speaker = self._speaker(seg, wall)
            if wall is not None and not self.attendant.is_self(speaker):  # Saras's own words never join a question
                self._recent.append((wall[1], text))
                if answered:
                    self._recent.clear()
            u = Utterance(speaker, text, tr.language, seg.start, seg.end)
            if prev is not None:
                await asyncio.wait({prev})
            log.info("utterance %.1f-%.1fs lang=%s speaker=%s chars=%d (transcribed in %.2fs%s)", u.start, u.end, u.language,
                     u.speaker, len(u.text), stt_s, ", early" if seg.early is not None else "")
            if os.environ.get("SARAS_LOG_TEXT"):  # off by default: logs never hold what people said
                log.info("  heard: %s", u.text)
            if (kind := parse_spoken_command(u.text)) and await self.live.request(kind, u.speaker, "voice"):
                if not self.live.leaving:
                    self.attendant.on_utterance(u, listen_only=True)  # kept (unless paused or notes are off), not answered
                return
            self.attendant.on_utterance(u, ended_at=cut, listen_only=answered, acknowledged=acked)
            if u.speaker == UNKNOWN and wall is not None:
                t = asyncio.ensure_future(self._relabel(u, wall))
                self._relabels.add(t)
                t.add_done_callback(self._relabels.discard)
        finally:
            done.set_result(None)
