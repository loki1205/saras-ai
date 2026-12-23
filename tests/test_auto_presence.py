import asyncio

from saras.adapter import SilencedSpeech
from saras.auto.presence import is_owner, owner_present
from saras.brain.attend import Attend
from saras.brain.llm import ScriptedLLM
from saras.speech.fake import FakeSpeechService, tone
from saras.types import JoinMode, Participant
from tests.conftest import MEET
from tests.test_attend import decider
from tests.test_echo import chunks, quiet


def test_owner_is_matched_by_display_name_only(owner):
    assert is_owner(Participant("1", "Ada"), owner)
    assert is_owner(Participant("1", "  ada   e "), owner)
    assert not is_owner(Participant("2", "Adam"), owner)
    assert not is_owner(Participant("3", "Bob"), owner)


def test_saras_is_never_mistaken_for_the_owner(owner):
    bot = owner.bot_display_name
    assert "Ada" in bot  # the bot carries the owner's name...
    assert not is_owner(Participant("b", bot, is_self=True), owner)
    assert not is_owner(Participant("b", bot), owner)  # ...even without the is_self flag
    assert not is_owner(Participant("c", "Saras"), owner)
    assert not is_owner(Participant("d", "Saras (Bob's AI assistant)"), owner)  # someone else's Saras


async def settle(fake, until, seconds=5):
    for _ in range(int(seconds / 0.02)):
        if until():
            return True
        await asyncio.sleep(0.02)
    return False


def make(a, tmp_path, speech=None, **kw):
    return Attend(a, speech or FakeSpeechService(["Ada, your update?"], sentence_ms=200), ScriptedLLM(decider), a.settings,
                  update="Finished the login fix.", meetings_dir=tmp_path / "m", caption_wait=0.05, gap_s=0.1, pause_s=0.2,
                  presence_settle_s=0.3, presence_interval_s=0.02, **kw)


async def test_owner_present_at_join_saras_never_speaks_and_still_records(fake, make_adapter, tmp_path):
    fake.audio_script = chunks(tone(1000) + quiet(3000))
    a = await make_adapter()
    speech = FakeSpeechService(["Ada, your update?"], sentence_ms=200)
    att = make(a, tmp_path, speech)
    run = asyncio.create_task(att.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    fake.participant("Ada")
    fake.add_caption("Bob", "Ada, your update", 0, 1000)
    assert await settle(fake, lambda: att.record.transcript)  # still transcribing
    await asyncio.sleep(1.0)  # long enough for the introduction and a reply, had they been allowed
    assert any("Ada Example is here, so Saras is just taking notes." in c for c in fake.last_bot.chats)
    assert not any("couldn't make it" in c or "taking notes for them" in c for c in fake.last_bot.chats)  # no stand-in announcement
    assert fake.output_pcm() == b"" and att.record.said == [] and speech.spoken == []
    assert a.muted
    await att.session.close("test over")
    record = await asyncio.wait_for(run, 5)
    assert record.transcript and record.presence[0]["owner_present"] is True
    assert att.record_path.exists()  # the record the briefing is built from


async def test_owner_absent_saras_stands_in_as_before(fake, make_adapter, tmp_path):
    fake.audio_script = chunks(tone(1000) + quiet(3000))
    a = await make_adapter()
    att = make(a, tmp_path)
    run = asyncio.create_task(att.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    fake.participant("Bob")
    assert await settle(fake, lambda: att.record.said)
    assert att.record.said[0].kind == "introduction" and not a.muted
    assert any("AI assistant" in c for c in fake.last_bot.chats)
    await att.session.close("test over")
    await asyncio.wait_for(run, 5)


async def test_owner_joining_mid_meeting_stops_speech_at_once_and_leaving_switches_back(fake, make_adapter, tmp_path):
    fake.audio_script = chunks(tone(1000) + quiet(500) + tone(1000) + quiet(30000))
    a = await make_adapter()
    speech = FakeSpeechService(["Hello all.", "Ada, your update?"], sentence_ms=300, sentence_delay=0.0)
    att = make(a, tmp_path, speech)
    att.attendant.pause_s = 0.05
    run = asyncio.create_task(att.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    assert await settle(fake, lambda: att.record.said and att.attendant._speaking)  # Saras is talking
    fake.participant("Ada")
    assert await settle(fake, lambda: a.muted)
    assert await settle(fake, lambda: not att.attendant._speaking, 1)
    assert att.record.said and att.record.said[-1].interrupted
    spoke_at = len(fake.output_pcm())
    await asyncio.sleep(0.5)
    assert len(fake.output_pcm()) <= spoke_at + 3200  # nothing more reached the call (at most the chunk in flight)
    assert any("is here, so Saras is just taking notes" in c for c in fake.last_bot.chats)
    fake.participant("Ada", "leave")
    assert await settle(fake, lambda: not a.muted)
    assert await settle(fake, lambda: any("standing in again" in c for c in fake.last_bot.chats))
    assert att.attendant.notetaker is False
    await att.session.close("test over")
    record = await asyncio.wait_for(run, 5)
    assert [p["owner_present"] for p in record.presence] == [True, False]


async def test_muting_is_a_hard_block_on_speak(fake, make_adapter):
    a = await make_adapter()
    await a.join(MEET)
    assert await settle(fake, lambda: fake.last_bot.state == "joined_recording")
    await asyncio.sleep(0.2)
    a.muted = True
    h = await a.speak(tone(500))
    assert isinstance(h, SilencedSpeech) and h.stopped
    await h.wait()
    await asyncio.sleep(0.2)
    assert fake.output_pcm() == b""
    a.muted = False
    h = await a.speak(tone(200))
    await h.wait()
    assert await settle(fake, lambda: fake.output_pcm() != b"", 2)


async def test_session_say_is_blocked_too(fake, make_adapter, settings):
    from saras.session import CallSession

    a = await make_adapter()
    s = CallSession(a, a.settings)
    await s.start(MEET)
    await s.wait_joined(5)
    a.muted = True
    h = await s.say(tone(500))
    assert h.stopped and fake.output_pcm() == b""
    await s.close()


async def test_speak_anyway_keeps_saras_speaking_with_the_owner_there(fake, make_adapter, tmp_path):
    fake.audio_script = chunks(tone(1000) + quiet(3000))
    a = await make_adapter()
    att = make(a, tmp_path, speak_anyway=True)
    run = asyncio.create_task(att.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    fake.participant("Ada")  # the owner is in the call...
    fake.participant("Bob")
    assert await settle(fake, lambda: att.record.said)  # ...and Saras speaks anyway
    assert att.record.said[0].kind == "introduction" and not a.muted
    assert not any("just taking notes" in c for c in fake.last_bot.chats)
    await att.session.close("test over")
    await asyncio.wait_for(run, 5)


async def test_fixed_lines_are_voiced_ahead_and_replayed_from_the_cache(fake, make_adapter, tmp_path):
    a = await make_adapter()
    speech = FakeSpeechService([], sentence_ms=200)
    att = make(a, tmp_path, speech)
    await att._prefetch(["I'll pass that to Ada Example."])
    assert att._voice_cache["I'll pass that to Ada Example."]
    played = []
    seen = []

    async def say(stream):
        async for c in stream:
            played.append(c)
    att.session.say = say  # type: ignore[method-assign]
    await att._say("I'll pass that to Ada Example.", lambda: seen.append(1))
    assert played == att._voice_cache["I'll pass that to Ada Example."] and seen == [1]
    assert speech.spoken.count("I'll pass that to Ada Example.") == 1  # voiced once, played from the cache
