"""Section 5 scenarios, run against a fake meeting (no audio), fake speech and a scripted LLM."""

import asyncio
import time

import pytest

from saras.brain.brain import Brain
from saras.brain.cost import CostTracker, MeteredLLM
from saras.brain.engine import Attendant
from saras.brain.guards import ChimeGuard, CommitmentChecker
from saras.brain.llm import LLMResult, ScriptedLLM
from saras.brain.record import MeetingRecord
from saras.speech.types import Utterance
from saras.types import Caption

BOT = "Saras (Ada Example's AI assistant)"
UPDATE = "Finished the login fix yesterday. Working on the CI pipeline today. Blocked on the API keys from infra."
NOTES = "If the deploy comes up, say infra is blocking it. The PR for the billing page merged this morning."


class FakeHandle:
    def __init__(self, seconds: float):
        self.seconds, self._stopped, self._ev = seconds, False, asyncio.Event()
        self.stopped_at: float | None = None

    @property
    def stopped(self):
        return self._stopped

    def stop(self):
        if not self._stopped:
            self._stopped, self.stopped_at = True, time.monotonic()
            self._ev.set()

    async def wait(self):
        try:
            await asyncio.wait_for(self._ev.wait(), self.seconds)
        except TimeoutError:
            pass


class Room:
    """An Attendant wired to fakes. `script` maps text found in the latest line to the LLM's decision."""

    def __init__(self, owner, script, update=UPDATE, notes=NOTES, speak_s=0.05, cap=0.5, chimes=3, context="", **kw):
        self.spoken: list[str] = []
        self.handles: list[FakeHandle] = []
        self.speak_s = speak_s
        self.clock = 0.0

        def responder(system, prompt):
            if system.startswith("You check a reply"):
                return {"commits": False}
            last = prompt.split("## Transcript so far (latest last)\n")[1].split("\n\nChoose")[0].splitlines()[-1]
            for key, decision in script.items():
                if key in last:
                    return decision
            return {"action": "silent"}

        self.llm = ScriptedLLM(responder)
        self.cost = CostTracker(cap)
        llm = MeteredLLM(self.llm, self.cost)
        self.record = MeetingRecord(url="https://meet.google.com/abc-defg-hij", owner=owner.name)
        self.att = Attendant(Brain(llm, owner, update, notes, context=context), CommitmentChecker(llm), self.record, owner, self.say,
                             self.cost, ChimeGuard(chimes), self_names={BOT}, update=update, clock=lambda: self.clock,
                             gap_s=kw.pop("gap_s", 0.05), pause_s=kw.pop("pause_s", 0.1), pause_timeout_s=kw.pop("pause_timeout_s", 1.0), **kw)
        self.t = 0.0

    async def say(self, text, on_first):
        self.spoken.append(text)
        on_first()
        h = FakeHandle(self.speak_s)
        self.handles.append(h)
        return h

    async def hear(self, speaker, text, lang="en", dur=2.0):
        u = Utterance(speaker, text, lang, self.t, self.t + dur)
        self.t += dur + 0.5
        self.clock = u.end
        self.att.on_utterance(u)
        await self.att.idle()
        return u


def d(action, reply="", **kw):
    return {"action": action, "reply": reply, **kw}


async def test_addressed_by_name_gives_the_update(owner):
    room = Room(owner, {"your update": d("speak", "Ada finished the login fix yesterday. Ada is working on the CI pipeline today.", gave_update=True)})
    await room.hear("Bob", "Ada, your update?")
    assert room.spoken == ["Ada finished the login fix yesterday. Ada is working on the CI pipeline today."]
    assert room.att.update_given
    assert "Finished the login fix" in room.llm.calls[0][1]
    assert room.record.said[0].kind == "speak" and room.record.said[0].latency_s is not None


async def test_round_robin_reaches_the_owner_without_the_name(owner):
    room = Room(owner, {"and next": d("speak", "Ada finished the login fix yesterday.", gave_update=True)})
    await room.hear("Bob", "Thanks Priya. Okay, and next...")
    assert len(room.spoken) == 1


async def test_implied_question_about_the_work_is_answered(owner):
    room = Room(owner, {"CI work": d("speak", "The CI pipeline is Ada's focus today.")})
    await room.hear("Bob", "What about the CI work?")
    assert room.spoken == ["The CI pipeline is Ada's focus today."]


async def test_chimes_in_at_the_next_pause_for_a_group_question(owner):
    room = Room(owner, {"anyone blocked": d("chime_in", "Ada is blocked on the API keys from infra.", reason="notes say API keys are blocked", confidence=0.9)})
    t0 = time.monotonic()
    await room.hear("Bob", "Is anyone blocked?")
    assert room.spoken == ["Ada is blocked on the API keys from infra."]
    assert time.monotonic() - t0 >= 0.1  # waited for the pause
    s = room.record.said[0]
    assert s.kind == "chime_in" and s.reason == "notes say API keys are blocked"


async def test_same_question_with_nothing_relevant_stays_silent(owner):
    room = Room(owner, {}, update="", notes="")
    await room.hear("Bob", "Is anyone blocked?")
    assert room.spoken == [] and "(none)" in room.llm.calls[0][1]


async def test_unrelated_talk_between_others_stays_silent(owner):
    room = Room(owner, {})
    for who, text in [("Bob", "I'm still on the invoicing export."), ("Priya", "Nice, I'm reviewing the mobile onboarding."),
                      ("Bob", "I'll need design input on that."), ("Priya", "I can sync with design today.")]:
        await room.hear(who, text)
    assert room.spoken == [] and room.record.said == [] and room.record.deferred == []
    assert len(room.record.transcript) == 4


async def test_chimes_in_when_someone_waits_on_work_the_notes_say_merged(owner):
    room = Room(owner, {"waiting on Ada": d("chime_in", "Ada's billing page PR merged this morning.", reason="notes say it merged", confidence=0.95)})
    await room.hear("Bob", "I'm still waiting on Ada's PR for the billing page.")
    assert room.spoken == ["Ada's billing page PR merged this morning."]


async def test_note_wish_is_followed_when_the_deploy_comes_up(owner):
    room = Room(owner, {"deploy": d("chime_in", "Infra is blocking the deploy.", reason="notes: say infra is blocking it", confidence=0.9)})
    await room.hear("Bob", "Has anyone looked at the deploy?")
    assert room.spoken == ["Infra is blocking the deploy."]
    assert "If the deploy comes up, say infra is blocking it." in room.llm.calls[0][1]


async def test_never_chimes_over_someone_who_keeps_talking(owner):
    # pause 0.25 s against talk every ~0.04 s: a wide margin even with Windows' ~16 ms timer steps
    room = Room(owner, {"blocked": d("chime_in", "Ada is blocked on API keys.", reason="notes", confidence=0.9)}, pause_s=0.25)
    u = Utterance("Bob", "Is anyone blocked?", "en", 0, 2)
    room.att.on_utterance(u)
    await asyncio.sleep(0.1)  # past the 500 ms wait (shortened here): the reply is on its way
    for i in range(12):  # Bob (or Priya) keeps talking for ~0.5 s
        await asyncio.sleep(0.04)
        room.att.on_caption(Caption("Priya", "well", 2.3 + i * 0.1, 2.5 + i * 0.1))
        assert room.spoken == []
    await room.att.idle()
    assert room.spoken == ["Ada is blocked on API keys."]


async def test_a_new_utterance_cancels_a_waiting_chime_in(owner):
    room = Room(owner, {"blocked": d("chime_in", "Ada is blocked on API keys.", reason="notes", confidence=0.9)}, pause_s=0.3)
    room.att.on_utterance(Utterance("Bob", "Is anyone blocked?", "en", 0, 2))
    await asyncio.sleep(0.15)
    await room.hear("Priya", "Not me, but the other thing is slipping.")  # sees "silent"
    assert room.spoken == []


async def test_stops_after_three_chime_ins(owner):
    room = Room(owner, {"blocked": d("chime_in", "Ada is blocked on API keys.", reason="notes", confidence=0.9)})
    for _ in range(5):
        await room.hear("Bob", "Is anyone blocked?")
    assert len(room.spoken) == 3 and room.att.chime.left == 0


async def test_low_confidence_chime_in_is_blocked(owner):
    room = Room(owner, {"blocked": d("chime_in", "Maybe.", reason="guess", confidence=0.2)})
    await room.hear("Bob", "Is anyone blocked?")
    assert room.spoken == []


async def test_chime_in_is_cut_to_two_sentences(owner):
    room = Room(owner, {"blocked": d("chime_in", "One. Two. Three.", reason="r", confidence=0.9)})
    await room.hear("Bob", "Is anyone blocked?")
    assert room.spoken == ["One. Two."]


async def test_deadline_request_is_deferred_and_logged_never_agreed(owner):
    room = Room(owner, {"Friday": d("speak", "Yes, Ada can have this done by Friday.")})
    await room.hear("Bob", "Can Ada have this done by Friday?")
    assert room.spoken == ["Good question. I'll pass that on to Ada Example and get back to you."]
    assert room.record.requests[0].item == "Can Ada have this done by Friday?"
    assert room.record.requests[0].kind == "commitment_request" and room.record.deferred


async def test_llm_check_also_replaces_a_commitment_the_code_misses(owner):
    llm_script = {"estimate": d("speak", "Leave the estimate with Ada.")}
    room = Room(owner, llm_script)
    # the second request is the commitment check: say yes
    orig = room.llm.script

    def responder(system, prompt):
        return {"commits": True} if system.startswith("You check a reply") else orig(system, prompt)

    room.llm.script = responder
    await room.hear("Bob", "What's the estimate for the migration?")
    assert room.spoken == ["Good question. I'll pass that on to Ada Example and get back to you."]


async def test_question_outside_the_owners_work_is_deferred(owner):
    room = Room(owner, {"vacation": d("defer", logged_item="Who covers on-call during the holidays?")})
    await room.hear("Bob", "Who covers on-call over the holidays? Does Ada know the vacation plan?")
    assert room.spoken == ["Good question. I'll pass that on to Ada Example and get back to you."]
    assert room.record.deferred[0].item == "Who covers on-call during the holidays?"
    assert room.record.requests == []


async def test_someone_talking_during_the_wait_cancels_the_reply(owner):
    room = Room(owner, {"Ada": d("speak", "Ada is on it.")}, gap_s=0.3)
    u = Utterance("Bob", "Ada, what do you think?", "en", 0, 2)
    task = room.att.on_utterance(u)
    await asyncio.sleep(0.05)
    room.att.on_caption(Caption("Priya", "Actually I wanted to say", 2.4, 3.5))  # starts after Bob ended
    await asyncio.gather(task, return_exceptions=True)
    assert room.spoken == []


async def test_captions_still_describing_the_same_utterance_do_not_cancel(owner):
    room = Room(owner, {"Ada": d("speak", "Ada is on it.")}, gap_s=0.15)
    task = room.att.on_utterance(Utterance("Bob", "Ada, what do you think?", "en", 0, 2))
    await asyncio.sleep(0.03)
    room.att.on_caption(Caption("Bob", "Ada, what do you think", 0, 2.1))  # lagging caption of the same speech
    await task
    assert room.spoken == ["Ada is on it."]


def brain_calls(room):
    return [c for c in room.llm.calls if not c[0].startswith("You check a reply")]


async def speaking_room(owner, speak_s=5.0):
    room = Room(owner, {"Ada": d("speak", "Ada finished the login fix yesterday.")}, speak_s=speak_s)
    room.clock = 2.0
    room.att.on_utterance(Utterance("Bob", "Ada, update?", "en", 0, 2))
    for _ in range(100):
        await asyncio.sleep(0.01)
        if room.handles:
            return room
    raise AssertionError("never spoke")


async def test_talking_over_saras_for_300ms_stops_her_within_200ms(owner):
    room = await speaking_room(owner)
    t0 = time.monotonic()
    room.att.on_caption(Caption("Bob", "wait, sorry", 2.0, 2.5))  # 500 ms of speech over Saras
    await room.handles[0]._ev.wait()
    assert room.handles[0].stopped and room.handles[0].stopped_at - t0 < 0.2
    await asyncio.sleep(0.05)
    assert room.record.interruptions == 1 and room.record.said[-1].interrupted
    await room.att.shutdown()


async def test_a_short_noise_does_not_stop_saras(owner):
    room = await speaking_room(owner)
    room.att.on_caption(Caption("Bob", "mm", 2.0, 2.1))
    assert not room.handles[0].stopped
    await room.att.shutdown()


async def test_a_caption_that_keeps_arriving_for_300ms_stops_saras(owner):
    room = await speaking_room(owner)
    for i in range(5):
        room.att.on_caption(Caption("Bob", "wa", 2.0, 2.05))
        await asyncio.sleep(0.08)
    assert room.handles[0].stopped
    await room.att.shutdown()


async def test_saras_own_echoed_voice_never_stops_her(owner):
    room = await speaking_room(owner)
    room.att.on_caption(Caption(BOT, "Ada finished the login fix yesterday", 2.0, 4.0))
    room.att.on_utterance(Utterance("Unknown", "Ada finished the login fix yesterday", "en", 2.0, 4.0))
    room.att.on_utterance(Utterance(BOT, "Ada finished the login fix yesterday", "en", 2.0, 4.0))
    await asyncio.sleep(0.1)
    assert not room.handles[0].stopped and len(room.spoken) == 1
    assert len(brain_calls(room)) == 1  # echoes never reached the brain
    await room.att.shutdown()


async def test_old_captions_from_before_saras_spoke_do_not_stop_her(owner):
    room = await speaking_room(owner)
    room.att.on_caption(Caption("Bob", "Ada, update?", 0.0, 1.9))
    assert not room.handles[0].stopped
    await room.att.shutdown()


async def test_hindi_meeting_is_understood_and_answered_in_english(owner):
    room = Room(owner, {"अदा": d("speak", "Ada finished the login fix yesterday.")})
    await room.hear("Priya", "अदा, आपका अपडेट क्या है?", lang="hi")
    assert room.spoken == ["Ada finished the login fix yesterday."]
    assert "(hi)" in room.llm.calls[0][1] and "English only" in room.llm.calls[0][0]
    assert room.record.transcript[0].language == "hi"


async def test_replies_are_at_most_three_sentences(owner):
    room = Room(owner, {"update": d("speak", "Ada did A. Ada did B. Ada did C. Ada did D. Ada did E.")})
    await room.hear("Bob", "Ada, your update?")
    assert room.spoken == ["Ada did A. Ada did B. Ada did C."]
    assert "third person" in room.llm.calls[0][0]


async def test_cost_cap_switches_to_defer_only(owner):
    room = Room(owner, {"Ada": d("speak", "Ada is on it.")}, cap=0.0004)  # one request exceeds it
    await room.hear("Bob", "Ada, how is the login fix?")
    assert room.spoken == ["Ada is on it."] and room.cost.capped
    n = len(brain_calls(room))
    await room.hear("Bob", "Ada, what about CI?")  # addressed: defer, no LLM
    await room.hear("Bob", "Is anyone blocked?")  # not addressed: silent
    assert room.spoken[1:] == ["Good question. I'll pass that on to Ada Example and get back to you."]
    assert len(brain_calls(room)) == n
    assert room.record.cost_cap_reached and room.record.deferred[0].item == "Ada, what about CI?"


async def test_introduction_once_at_a_natural_pause(owner):
    room = Room(owner, {}, pause_s=0.15)
    room.att.on_caption(Caption("Bob", "so", 0, 1))
    t0 = time.monotonic()
    await room.att.introduce()
    await room.att.introduce()
    assert room.spoken == ["Hey everyone, I'm Saras, Ada Example's AI assistant. Ada Example couldn't make it today, so I'll cover the update and pass along any questions."]
    assert time.monotonic() - t0 >= 0.15 and room.record.said[0].kind == "introduction"


async def test_update_is_not_repeated_once_given(owner):
    room = Room(owner, {"update": d("speak", "Ada finished login.", gave_update=True)})
    await room.hear("Bob", "Ada, your update?")
    await room.hear("Bob", "Ada, your update?")
    assert "already given: yes" in brain_calls(room)[-1][1]


async def test_the_update_is_never_given_twice_when_a_quick_answer_wins_the_race(owner):
    room = Room(owner, {"No blockers": d("speak", "Ada finished the login fix yesterday.", gave_update=True)})
    u = Utterance("Arjun", "Yesterday I finished retries. No blockers.", "en", 0.0, 2.0)
    room.clock = u.end
    task = room.att.on_utterance(u)  # the brain starts deciding to give the update after Arjun...
    room.att.update_given = True  # ...but a quick answer to "Saras, your update?" got there first
    await task
    await room.att.idle()
    assert room.spoken == []
