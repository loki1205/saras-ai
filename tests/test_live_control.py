"""Story 7: Pause, Stop notes and Leave, from the page/CLI path, the meeting chat and spoken requests."""

import asyncio
import json

import pytest

from saras.brain.attend import Attend
from saras.brain.brain import Action, DecisionError, parse_decision
from saras.brain.llm import ScriptedLLM
from saras.briefing.model import control_notes, transcript_text
from saras.live import LiveControl, parse_chat_command, parse_spoken_command
from saras.speech.fake import FakeSpeechService, tone
from saras.speech.types import Utterance
from saras.types import JoinMode
from tests.conftest import MEET
from tests.test_echo import chunks, quiet


def utt(speaker, text, start=0.0):
    return Utterance(speaker, text, "en", start, start + 1)


async def until(cond, seconds=5):
    for _ in range(int(seconds / 0.02)):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not reached")


async def start(fake, make_adapter, tmp_path, speech=None, llm=None, **kw):
    a = await make_adapter()
    att = Attend(a, speech or FakeSpeechService(sentence_ms=200), llm or ScriptedLLM(), a.settings, update="Finished the login fix.",
                 meetings_dir=tmp_path / "meetings", caption_wait=0.05, gap_s=0.05, pause_s=0.1, **kw)
    run = asyncio.create_task(att.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    await until(lambda: not att.attendant.notetaker or att.force_notetaker)
    return att, run


async def finish(att, run):
    await att.session.close("test over")
    return await asyncio.wait_for(run, 5)


# ---- parsing ---------------------------------------------------------------------

@pytest.mark.parametrize("text,want", [
    ("saras pause", "pause"), ("Saras, resume", "resume"), ("saras stop notes", "stop_notes"),
    ("Saras stop taking notes", "stop_notes"), ("saras stop recording", "stop_notes"), ("saras leave", "leave"),
    ("saras please leave", "leave"), ("saras you can go", "leave"), ("pause the build", None), ("saras what about CI?", None),
])
def test_chat_commands(text, want):
    assert parse_chat_command(text) == want


@pytest.mark.parametrize("text,want", [
    ("Saras, pause", "pause"), ("Saras, stop taking notes", "stop_notes"), ("Saras, you can leave", "leave"),
    ("Saras, resume please", "resume"), ("Saras, could you stop recording", "stop_notes"),
    ("Let's pause for a second", None), ("Bob, you can leave early today", None), ("Saras what is Ada doing", None),
])
def test_spoken_commands(text, want):
    assert parse_spoken_command(text) == want


def test_the_brain_has_a_control_action():
    d = parse_decision(json.dumps({"action": "control", "control": "stop notes"}))
    assert d.action is Action.CONTROL and d.control == "stop_notes"
    with pytest.raises(DecisionError):
        parse_decision(json.dumps({"action": "control", "control": "dance"}))


# ---- the controls -----------------------------------------------------------------

async def test_pause_stops_speech_and_recording_and_resume_restarts_both(fake, make_adapter, tmp_path, monkeypatch):
    now = [605.0]
    monkeypatch.setattr(LiveControl, "now", property(lambda self: now[0]))
    att, run = await start(fake, make_adapter, tmp_path)
    att.attendant.on_utterance(utt("Bob", "before the pause"))
    speaking = asyncio.create_task(att.attendant._speak("A long answer. And another sentence. And more.", "speak"))
    await until(lambda: att.attendant._speaking)
    t0 = asyncio.get_running_loop().time()
    assert await att.live.request("pause", source="page")
    assert asyncio.get_running_loop().time() - t0 < 2
    assert att.adapter.muted and att.live.paused
    await asyncio.gather(speaking, return_exceptions=True)
    att.attendant.on_utterance(utt("Bob", "said while paused", 610))
    assert not await att.live.request("pause", source="cli")  # already paused
    now[0] = 732.0
    assert await att.live.request("resume", source="page")
    assert not att.adapter.muted
    att.attendant.on_utterance(utt("Bob", "after the pause", 740))
    rec = await finish(att, run)
    texts = [u.text for u in rec.transcript]
    assert "before the pause" in texts and "after the pause" in texts and "said while paused" not in texts
    assert rec.pauses == [{"start": 605.0, "end": 732.0}]
    assert "paused 10:05 to 12:12" in " ".join(control_notes(rec))
    assert "Saras was paused 10:05 to 12:12" in transcript_text(rec, att.settings)


async def test_pause_blocks_speaking_until_resume_even_if_the_owner_leaves(fake, make_adapter, tmp_path):
    att, run = await start(fake, make_adapter, tmp_path)
    await att.live.pause()
    await att.attendant._speak("anything", "speak")  # the engine refuses
    assert att.attendant.record.said == []
    await att._set_notetaker(False, "owner left")  # presence changes must not unmute a paused Saras
    assert att.adapter.muted
    await finish(att, run)


async def test_stop_notes_saves_nothing_more_but_saras_still_answers(fake, make_adapter, tmp_path):
    llm = ScriptedLLM(lambda s, p: {"commits": False} if s.startswith("You check a reply") else
                      {"action": "speak", "reply": "Ada finished the login fix."} if "login" in p.split("Transcript so far")[-1] else {"action": "silent"})
    speech = FakeSpeechService(sentence_ms=100)
    att, run = await start(fake, make_adapter, tmp_path, speech=speech, llm=llm)
    att.attendant.on_utterance(utt("Bob", "kept line"))
    assert await att.live.request("stop_notes", source="page")
    assert "Saras has stopped taking notes." in fake.last_bot.chats
    assert not await att.live.request("stop_notes", source="page")
    task = att.attendant.on_utterance(utt("Bob", "Ada, how is the login fix?", 20), ended_at=asyncio.get_running_loop().time())
    await task
    await att.attendant.idle()
    assert "Ada finished the login fix." in speech.spoken  # still answers
    for i in range(30):  # the rolling window stays short
        att.attendant.on_utterance(utt("Bob", f"chatter {i}", 30 + i), listen_only=True)
    assert len(att.attendant.record.transcript) <= 12
    rec = await finish(att, run)
    texts = [u.text for u in rec.transcript]
    assert texts == ["kept line"]
    assert all("login fix" not in s.text for s in rec.said)  # what Saras said after the stop is not saved either
    saved = json.loads(att.record_path.read_text(encoding="utf-8"))
    assert "chatter" not in json.dumps(saved) and saved["notes_stopped_at"] is not None
    assert "Notes stopped at" in " ".join(control_notes(rec))


async def test_leave_leaves_at_once_and_the_record_is_saved(fake, make_adapter, tmp_path):
    att, run = await start(fake, make_adapter, tmp_path)
    att.attendant.on_utterance(utt("Bob", "something said"))
    t0 = asyncio.get_running_loop().time()
    assert await att.live.request("leave", source="cli")
    rec = await asyncio.wait_for(run, 2)
    assert asyncio.get_running_loop().time() - t0 < 2
    assert fake.last_bot.left and rec.end_reason.startswith("asked to leave")
    assert att.record_path.is_file() and "asked Saras to leave" in " ".join(control_notes(rec))


async def test_notetaker_only_never_speaks_whatever_the_presence(fake, make_adapter, tmp_path):
    att, run = await start(fake, make_adapter, tmp_path, force_notetaker=True)
    assert att.adapter.muted and att.attendant.notetaker
    assert att.live.snapshot()["mode"] == "notetaker"
    fake.participant("Ada")
    fake.participant("Ada", "leave")
    await asyncio.sleep(0.4)
    assert att.adapter.muted and att.attendant.notetaker
    await finish(att, run)


# ---- chat -------------------------------------------------------------------------

async def test_chat_commands_from_the_owner_and_from_others(fake, make_adapter, tmp_path):
    att, run = await start(fake, make_adapter, tmp_path)
    fake.chat("Bob", "saras pause")  # not the owner: ignored
    await asyncio.sleep(0.3)
    assert not att.live.paused
    fake.chat("Ada", "saras pause")
    await until(lambda: att.live.paused)
    fake.chat("Ada E", "saras resume")  # any of the owner's display names
    await until(lambda: not att.live.paused)
    fake.chat("Bob", "saras stop recording")  # anyone may ask for this
    await until(lambda: att.live.notes_stopped)
    fake.chat("Cleo", "saras leave")  # and for this
    rec = await asyncio.wait_for(run, 5)
    log = " ".join(rec.control_log)
    assert "Bob" in log and "Cleo" in log and "in the chat" in log


# ---- spoken -----------------------------------------------------------------------

async def spoken_call(fake, make_adapter, tmp_path, lines, llm=None):
    """Each line is (speaker, words); they are heard one after the other."""
    audio = b"".join(tone(900) + quiet(1100) for _ in lines) + quiet(500)
    fake.audio_script = chunks(audio)
    speech = FakeSpeechService([w for _, w in lines], sentence_ms=100)
    att, run = await start(fake, make_adapter, tmp_path, speech=speech, llm=llm)
    for i, (who, words) in enumerate(lines):
        fake.add_caption(who, words, i * 2000, 1000)
    return att, run


async def test_spoken_requests_from_the_owner(fake, make_adapter, tmp_path):
    att, run = await spoken_call(fake, make_adapter, tmp_path,
                                 [("Ada", "Saras, pause"), ("Ada", "Saras, resume"), ("Ada", "Saras, stop taking notes"),
                                  ("Ada", "Saras, you can leave")])
    rec = await asyncio.wait_for(run, 15)
    assert rec.pauses and rec.pauses[0]["end"] is not None
    assert rec.notes_stopped_at is not None and rec.end_reason.startswith("asked to leave")
    assert not any("pause" in u.text for u in rec.transcript if u.text == "Saras, pause")


async def test_a_spoken_pause_from_someone_else_is_ignored_but_stop_and_leave_are_obeyed(fake, make_adapter, tmp_path):
    att, run = await spoken_call(fake, make_adapter, tmp_path,
                                 [("Bob", "Saras, pause"), ("Bob", "Saras, stop recording"), ("Cleo", "Saras, you can leave")])
    rec = await asyncio.wait_for(run, 15)
    assert rec.pauses == []
    assert rec.notes_stopped_at is not None
    assert any("Bob" in line for line in rec.control_log) and any("Cleo" in line for line in rec.control_log)


async def test_a_paused_saras_still_hears_the_owner_say_resume(fake, make_adapter, tmp_path):
    att, run = await spoken_call(fake, make_adapter, tmp_path, [("Ada", "Saras, pause"), ("Bob", "private talk"), ("Ada", "Saras, resume")])
    await until(lambda: att.live.paused is False and att.record.pauses and att.record.pauses[0]["end"] is not None, 15)
    rec = await finish(att, run)
    assert "private talk" not in [u.text for u in rec.transcript]


async def test_the_brain_can_route_a_control_request(fake, make_adapter, tmp_path):
    llm = ScriptedLLM(lambda s, p: {"action": "control", "control": "stop_notes"} if "not record" in p.split("Transcript so far")[-1] else {"action": "silent"})
    att, run = await spoken_call(fake, make_adapter, tmp_path, [("Bob", "Could we not record this part")], llm=llm)
    await until(lambda: att.live.notes_stopped, 15)
    rec = await finish(att, run)
    assert "Bob" in " ".join(rec.control_log)
