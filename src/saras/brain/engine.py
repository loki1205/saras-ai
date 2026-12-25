"""The Attendant: turn-taking, interruptions, chime-ins and the rules around the brain.

It knows nothing about audio or Attendee. The pipeline (attend.py) feeds it finished utterances and
captions and gives it a `say` function. Times from captions are recording seconds; waits use the
event loop clock.
"""

from __future__ import annotations

import asyncio
import collections
import re
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from ..logs import log
from ..settings import Owner
from ..speech.matching import UNKNOWN
from ..speech.types import Utterance
from ..types import Caption
from .brain import Action, Brain, BrainState, Decision
from .cost import CostTracker
from .guards import REPLY_MAX_SENTENCES, ChimeGuard, CommitmentChecker, deferral, limit_sentences
from .record import Deferred, MeetingRecord, Said

ROLLING_LINES = 12  # when notes are stopped the brain keeps only this much, in memory
CAPTION_SLACK_S = 0.25  # captions trail the audio; ignore ones that only describe the utterance just heard


class Handle(Protocol):
    @property
    def stopped(self) -> bool: ...
    def stop(self) -> None: ...
    async def wait(self) -> None: ...


Say = Callable[[str, Callable[[], None]], Awaitable[Handle]]


def introduction(owner: Owner) -> str:
    return (f"Hey everyone, I'm Saras, {owner.name}'s AI assistant. {owner.name} couldn't make it today, "
            "so I'll cover the update and pass along any questions.")


class Attendant:
    def __init__(self, brain: Brain, checker: CommitmentChecker, record: MeetingRecord, owner: Owner, say: Say,
                 cost: CostTracker, chime: ChimeGuard, *, self_names: set[str] | None = None, update: str = "",
                 clock: Callable[[], float] = lambda: 0.0, gap_s: float = 0.5, pause_s: float = 1.0,
                 pause_timeout_s: float = 8.0, interrupt_s: float = 0.3,
                 on_control: Callable[[str, str], Awaitable[None]] | None = None):
        self.brain, self.checker, self.record, self.owner, self.say = brain, checker, record, owner, say
        self.cost, self.chime, self.update, self.clock = cost, chime, update, clock
        self.self_names = {n.casefold() for n in (self_names or set())} | {"saras"}
        self.gap_s, self.pause_s, self.pause_timeout_s, self.interrupt_s = gap_s, pause_s, pause_timeout_s, interrupt_s
        self.update_given = False
        self.quick_answers = None  # QuickAnswers, set by the pipeline
        self.acknowledgement = "Good question, one sec."
        self.introduced = False
        self._intro_spoken = False
        self.paused = False  # the owner paused Saras: no speech, nothing recorded
        self.on_control = on_control  # (request, speaker): a spoken request to pause, resume, stop notes or leave
        self.notes_stopped = False
        self.notetaker = False  # the owner is in the meeting: Saras listens and records but never speaks
        self._task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self._lock = asyncio.Lock()
        self._barge = asyncio.Event()
        self._gap_u: Utterance | None = None
        self._last_other = 0.0  # loop time of the last caption from someone else
        self._speaking = False
        self._handle: Handle | None = None
        self._stop_asked = False
        self._speak_clock = 0.0
        self._speak_wall = 0.0  # real time when Saras started speaking
        self._gap_wall = 0.0
        self._since: dict[str, float] = {}
        self.spoke_until = -1e9  # recording time when Saras last stopped speaking (its own echo comes after)
        self.spoke_until_wall = 0.0  # the same, in real time
        self.spoken_spans: collections.deque = collections.deque(maxlen=20)  # (start, end) real times Saras spoke
        self._stages: dict[float, dict[str, float]] = {}  # per reply, keyed by when the utterance ended: for the timing log
        self._names = re.compile(r"\b(?:%s)\b" % "|".join(re.escape(n) for n in owner.display_names or (owner.name,)), re.I)

    def is_self(self, speaker: str) -> bool:
        return speaker.casefold() in self.self_names

    # ---- input from the pipeline -------------------------------------------------

    def on_caption(self, cap: Caption) -> None:
        """A caption arrived. Captions carry speaker names, so Saras's own voice never counts."""
        if self.is_self(cap.speaker):
            return
        now = asyncio.get_running_loop().time()
        self._last_other = now
        # Meet's captions carry the real time, while the audio clock can drift tens of seconds behind on a busy
        # machine. Compare real-time captions with real time: a caption that started before Saras's turn (the
        # question itself, arriving late) is not someone talking over Saras.
        real = cap.start > 1e9
        if self._gap_u is not None:
            if (cap.start > self._gap_wall if real else cap.end > self._gap_u.end + CAPTION_SLACK_S):
                self._barge.set()
        speak_from = self._speak_wall if real else self._speak_clock
        if not self._speaking or cap.end <= speak_from or (real and cap.start < speak_from - 0.3):
            return
        overlap = cap.end - max(cap.start, speak_from)
        first = self._since.setdefault(cap.speaker, now)
        if overlap >= self.interrupt_s or now - first >= self.interrupt_s:
            self._interrupt(cap.speaker)

    def _interrupt(self, who: str) -> None:
        if self._handle is None:
            if not self._stop_asked:
                self._stop_asked = True
                self.record.interruptions += 1
            return
        if not self._handle.stopped:
            log.info("interrupted by %s: stopping", who)
            self.record.interruptions += 1
            self._handle.stop()

    def on_utterance(self, u: Utterance, ended_at: float | None = None, listen_only: bool = False,
                     acknowledged: bool = False) -> asyncio.Task | None:
        """A finished utterance. Saras's own voice (or an unknown speaker while she talks) is only logged.
        While paused nothing is kept at all."""
        if self.paused:
            return None
        self.record.add_utterance(u)
        self._trim()
        if listen_only or self.is_self(u.speaker) or self.notetaker:
            return None
        if self._speaking and u.speaker == UNKNOWN and not acknowledged:  # most likely Saras's own voice
            return None
        if self._task and not self._task.done():
            self._task.cancel()
        loop = asyncio.get_running_loop()
        self._task = self._spawn(self._respond(u, ended_at if ended_at is not None else loop.time()))
        return self._task

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t

    async def idle(self) -> None:
        """Wait until nothing is pending (tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _trim(self) -> None:
        """With notes stopped, only a short rolling window stays in memory; none of it is ever saved."""
        if self.notes_stopped:
            del self.record.transcript[:-ROLLING_LINES]
            del self.record.said[:-5]
            self.record.deferred.clear()
            self.record.requests.clear()

    def stop_recording(self) -> MeetingRecord:
        """Notes stop for the rest of the meeting. Returns the record as it stands: that is what gets saved.
        From now on the brain works on a fresh, in-memory record that is never written anywhere."""
        saved = self.record
        if not self.notes_stopped:
            self.notes_stopped = True
            self.record = MeetingRecord(url=saved.url, title=saved.title, owner=saved.owner)
            self.record.transcript = list(saved.transcript[-ROLLING_LINES:])
            self.record.said = list(saved.said[-5:])
        return saved

    async def halt(self) -> None:
        """Stop talking now and drop anything pending (Pause and Leave)."""
        if self._handle is not None and not self._handle.stopped:
            self._handle.stop()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def set_paused(self, on: bool) -> None:
        self.paused = on
        if on:
            await self.halt()

    async def set_notetaker(self, on: bool) -> None:
        """Switch between stand-in and silent notetaker. Going silent stops any speech and drops anything pending at once."""
        self.notetaker = on
        if not on:
            return
        if self._handle is not None and not self._handle.stopped:
            self._handle.stop()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---- deciding and speaking ----------------------------------------------------

    async def introduce(self) -> None:
        """Say who Saras is, once, at the first natural pause."""
        if self.introduced or self.notetaker:
            return
        self.introduced = True
        if await self._wait_pause(asyncio.get_running_loop().time(), 3 * self.pause_timeout_s):
            await self._speak(introduction(self.owner), "introduction")

    def _needs_intro_first(self, kind: str) -> bool:
        """Saras always says who it is before anything else, even when a reply is ready before the
        introduction's pause comes (seen on Windows, whose coarser timers let a reply win the race)."""
        return kind != "introduction" and self.introduced and not self._intro_spoken

    def can_answer_now(self) -> bool:
        return not (self.notetaker or self.paused or self._speaking or self.cost.capped)

    def quick(self, kind: str, text: str, speaker: str, ended_at: float) -> bool:
        """Answer at once from what is ready (see quick.py). Returns True if Saras is now answering this line."""
        if not self.can_answer_now():
            return False
        if kind == "defer":
            item = text.strip()
            entry = Deferred(item, speaker, "commitment_request")
            self.record.deferred.append(entry)
            self.record.requests.append(entry)
            log.info("quick deferral (request) from %s: %s", speaker, item)
            self._spawn(self._speak(deferral(self.owner), "defer", item, ended_at))
            return True
        if kind == "acknowledge":
            log.info("quick acknowledgement for %s", speaker)
            self._spawn(self._speak(self.acknowledgement, "acknowledge", "", ended_at))
            return False  # the real answer still comes from the brain
        answer = self.quick_answers.get(kind) if self.quick_answers else ""
        if not answer:
            return False
        log.info("quick answer (%s) for %s", kind, speaker)
        if kind == "update":
            self.update_given = True
            self._spawn(self._speak_update(answer, f"quick: {kind}", ended_at))
        else:
            self._spawn(self._speak(answer, "speak", f"quick: {kind}", ended_at))
        return True

    async def _speak_update(self, text: str, reason: str, ended_at: float | None) -> None:
        """Give the update. If someone talked over it straight away, it was not heard: it can be given again."""
        before = len(self.record.said)
        await self._speak(text, "speak", reason, ended_at)
        new = self.record.said[before:]
        if new and new[-1].interrupted:
            self.update_given = False
            log.info("the update was interrupted: it can be given again")

    async def _respond(self, u: Utterance, ended_at: float) -> None:
        if self.cost.capped:
            self.record.cost_cap_reached = True
            if self._names.search(u.text):
                await self._defer(u, u.text, "question", ended_at)
            return
        self._barge.clear()
        self._gap_u = u
        self._gap_wall = time.time() - 0.3  # real time: captions that start after this are new speech
        loop = asyncio.get_running_loop()
        stages = self._stages.setdefault(ended_at, {})
        stages["heard"] = loop.time() - ended_at  # transcription and speaker matching
        t_think = loop.time()
        state = BrainState(self.chime.left, self.update_given)
        decision = asyncio.create_task(self.brain.decide(self.record, state))
        try:
            try:
                await asyncio.wait_for(self._barge.wait(), self.gap_s)
                log.info("someone started speaking during the %d ms wait: reply cancelled", self.gap_s * 1000)
                return
            except TimeoutError:
                pass
            d = await decision
            stages["think"] = loop.time() - t_think
        finally:
            self._gap_u = None
            if not decision.done():
                decision.cancel()
        await self._act(u, d, ended_at)

    async def _act(self, u: Utterance, d: Decision, ended_at: float) -> None:
        if self.notetaker or self.paused:
            return
        if d.action is Action.SILENT:
            return
        if d.action is Action.CONTROL:
            if self.on_control is not None:
                await self.on_control(d.control, u.speaker)
            return
        if d.action is Action.DEFER:
            await self._defer(u, d.logged_item or u.text, "question", ended_at)
            return
        reply = limit_sentences(d.reply, REPLY_MAX_SENTENCES)
        if d.action is Action.CHIME_IN:
            if (why := self.chime.check(d)) is not None:
                log.info("chime-in blocked: %s", why)
                return
            reply = self.chime.trim(reply)
        t_check = asyncio.get_running_loop().time()
        commits = await self.checker.commits(u.text, reply, self.update)
        self._stages.setdefault(ended_at, {})["check"] = asyncio.get_running_loop().time() - t_check
        if commits:
            if d.action is Action.CHIME_IN:
                log.info("chime-in dropped: it would commit the owner to something")
                return
            log.info("reply replaced with the deferral: it agreed to something")
            await self._defer(u, u.text, "commitment_request", ended_at)
            return
        if d.action is Action.CHIME_IN:
            if not await self._wait_pause(ended_at):
                log.info("chime-in dropped: no natural pause")
                return
            self.chime.used_one()
            log.info("chime-in (%s): %s", d.reason, reply)
            await self._speak(reply, "chime_in", d.reason, ended_at)
            return
        if d.gave_update:
            if self.update_given:  # given meanwhile (a quick answer won the race): never twice in a row
                log.info("reply dropped: the update was already given")
                return
            self.update_given = True
            await self._speak_update(reply, d.reason, ended_at)
            return
        await self._speak(reply, "speak", d.reason, ended_at)

    async def _defer(self, u: Utterance, item: str, kind: str, ended_at: float) -> None:
        entry = Deferred(item, u.speaker, kind)
        self.record.deferred.append(entry)
        if kind == "commitment_request":
            self.record.requests.append(entry)
        log.info("deferred (%s) from %s: %s", kind, u.speaker, item)
        await self._speak(deferral(self.owner), "defer", item, ended_at)

    async def _wait_pause(self, since: float, timeout: float | None = None) -> bool:
        """True once nobody else has spoken for pause_s (counted from `since` at the earliest)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (self.pause_timeout_s if timeout is None else timeout)
        while True:
            now = loop.time()
            remaining = max(self._last_other, since) + self.pause_s - now
            if remaining <= 0:
                return True
            if now >= deadline:
                return False
            await asyncio.sleep(min(remaining, 0.05))

    async def _speak(self, text: str, kind: str, reason: str = "", ended_at: float | None = None) -> None:
        async with self._lock:
            if self.notetaker or self.paused:  # a hard stop, whatever got us here
                return
            if kind == "introduction":
                if self._intro_spoken:
                    return
                self._intro_spoken = True
            elif self._needs_intro_first(kind):
                self._intro_spoken = True
                await self._say_locked(introduction(self.owner), "introduction", "", None)
                if self.notetaker or self.paused or self._stop_asked:
                    return
            await self._say_locked(text, kind, reason, ended_at)

    async def _say_locked(self, text: str, kind: str, reason: str, ended_at: float | None) -> None:
        """Speak one line. The caller holds self._lock."""
        loop = asyncio.get_running_loop()
        first: list[float] = []
        self._speak_clock = self.clock()
        self._speak_wall = time.time()
        self._since.clear()
        self._stop_asked = False
        self._speaking = True
        said = Said(text, kind, reason, at=self._speak_clock)
        self.record.said.append(said)
        handle: Handle | None = None
        try:
            handle = self._handle = await self.say(text, lambda: first.append(loop.time()))
            if self._stop_asked:
                handle.stop()
            await handle.wait()
        except asyncio.CancelledError:
            if handle is not None:
                handle.stop()
            said.interrupted = True
            raise
        finally:
            self._speaking = False
            self._handle = None
            self.spoke_until = self.clock()
            self.spoke_until_wall = time.time()
            self.spoken_spans.append((self._speak_wall, self.spoke_until_wall))
        said.interrupted = handle.stopped
        if first and ended_at is not None:
            said.latency_s = round(first[0] - ended_at, 3)
            st = self._stages.pop(ended_at, {})
            known = sum(st.values())
            log.info("reply timing: transcribe %.1fs, think %.1fs, check %.1fs, voice %.1fs, total %.1fs",
                     st.get("heard", 0), st.get("think", 0), st.get("check", 0), max(0.0, said.latency_s - known), said.latency_s)
        if len(self._stages) > 50:
            self._stages.clear()
