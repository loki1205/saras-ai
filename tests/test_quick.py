"""Quick answers: standup questions answered at once from the update, voiced ahead of time."""

import asyncio
import dataclasses

from saras.brain.attend import Attend
from saras.brain.llm import ScriptedLLM
from saras.brain.quick import QuickAnswers, Router, from_update
from saras.speech.fake import FakeSpeechService, tone
from saras.speech.vad import VadSegmenter
from saras.types import AudioFrame, JoinMode
from saras.work.update import CANCELLED_UPDATE
from tests.conftest import MEET
from tests.test_echo import chunks, quiet

UPDATE = "Yesterday: Ada finished the login fix.\nToday: Ada is working on the API docs.\nBlockers: Waiting on API keys from Divya."


def test_update_is_split_into_ready_to_speak_parts():
    q = from_update(UPDATE)
    assert q.yesterday == "Yesterday, Ada finished the login fix."
    assert q.today == "Today, Ada is working on the API docs."
    assert q.blockers == "Blockers: Waiting on API keys from Divya."
    assert q.update == f"{q.yesterday} {q.today} {q.blockers}"
    assert from_update("Today: finished nothing\nBlockers: none").blockers == "No blockers."
    assert from_update("Shipped the release, all good.") == QuickAnswers(update="Shipped the release, all good.")
    assert from_update(CANCELLED_UPDATE, CANCELLED_UPDATE) == QuickAnswers()  # cancelled: nothing to give
    assert from_update("") == QuickAnswers()


def router(owner, acknowledge=True):
    return Router(owner, from_update(UPDATE), acknowledge=acknowledge)


def test_standup_questions_from_a_real_meeting(owner):
    r = router(owner)
    assert r.route("So, Saras, what's the update?") == "update"
    assert r.route("Ada, your update?") == "update"
    assert r.route("So, what is he working on today?") == "today"
    assert r.route("And is anything blocking him?") == "blockers"
    assert r.route("What did Ada get done yesterday?") == "yesterday"
    assert r.route("What's she doing today and is anything blocking Ada?") == "update"  # several parts: all of it


def test_requests_get_the_deferral(owner):
    r = router(owner)
    assert r.route("So, can he finish this by Friday?") == "defer"
    assert r.route("Saras, can Ada take the migration?") == "defer"
    assert r.route("Could Ada review my PR today?") == "defer"


def test_lines_not_about_the_owner_are_left_alone(owner):
    r = router(owner)
    assert r.route("Bob, what's your update?") is None
    assert r.route("I finished the login page yesterday, no blockers.") is None
    assert r.route("What is Bob doing today, is he blocked?", others=["Bob Smith", "Ada Example"]) is None
    assert r.route("Ada is blocked on keys, I'll help her.") is None  # a statement, not a question
    assert r.route("ok") is None


def test_other_questions_get_a_short_acknowledgement_only_if_wanted(owner):
    assert router(owner).route("Saras, what does Ada think about the new design?") == "acknowledge"
    assert router(owner, acknowledge=False).route("Saras, what does Ada think about the new design?") is None


def test_the_vad_starts_transcribing_at_the_first_pause():
    paused = []
    seg = VadSegmenter(on_pause=lambda i, pcm: paused.append((i, pcm)))
    out = []
    pcm = tone(800) + quiet(600)
    for i in range(0, len(pcm), 3200):
        out += seg.feed(AudioFrame(pcm[i:i + 3200], i // 32))
    assert len(out) == 1 and len(paused) == 1
    assert out[0].early == paused[0][0] and out[0].pcm == paused[0][1]  # the early transcription covers it all


def test_an_early_transcription_is_dropped_when_they_keep_talking():
    paused = []
    seg = VadSegmenter(on_pause=lambda i, pcm: paused.append(i))
    out = []
    pcm = tone(600) + quiet(200) + tone(600) + quiet(600)  # a short pause, then more words
    for i in range(0, len(pcm), 3200):
        out += seg.feed(AudioFrame(pcm[i:i + 3200], i // 32))
    assert len(out) == 1 and len(paused) == 2 and out[0].early == paused[1]


async def test_a_standup_question_is_answered_from_the_ready_clip_without_the_llm(fake, make_adapter, tmp_path):
    fake.audio_script = chunks(tone(1000) + quiet(900) + tone(1000) + quiet(3000))
    a = await make_adapter()
    settings = dataclasses.replace(a.settings, quick_answers=True)
    speech = FakeSpeechService(["Morning everyone, let's start.", "Ada, your update?"], sentence_ms=200)
    llm = ScriptedLLM(lambda system, prompt: {"action": "silent"})
    att = Attend(a, speech, llm, settings, update=UPDATE, meetings_dir=tmp_path / "m",
                 caption_wait=0.05, gap_s=0.1, pause_s=0.2)
    run = asyncio.create_task(att.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    fake.participant("Bob")
    fake.add_caption("Bob", "morning", 0, 1200)
    fake.add_caption("Bob", "Ada, your update", 1900, 1300)
    for _ in range(300):
        await asyncio.sleep(0.05)
        if any(s.reason == "quick: update" for s in att.record.said) and not att.attendant._speaking:
            break
    await att.session.close("test over")
    record = await asyncio.wait_for(run, 5)
    quick = [s for s in record.said if s.reason == "quick: update"]
    assert quick and quick[0].text == from_update(UPDATE).update
    assert att.attendant.update_given
    # the update question never went to the brain: its prompts only ever end with the first line
    assert not any(p.rstrip().endswith("Ada, your update?") for _, p in llm.calls if "## Transcript" in p)


async def test_a_new_update_during_the_meeting_is_used_from_then_on(fake, make_adapter, tmp_path):
    a = await make_adapter()
    settings = dataclasses.replace(a.settings, quick_answers=True)
    speech = FakeSpeechService([], sentence_ms=50)
    att = Attend(a, speech, ScriptedLLM(), settings, update=UPDATE, meetings_dir=tmp_path / "m")
    att._prefetch_task = asyncio.create_task(asyncio.sleep(0))  # as if Saras were already standing in
    att.attendant.update_given = True
    new = "Yesterday: Ada shipped the release.\nToday: Ada is on holiday prep.\nBlockers: none"
    att.refresh(update=new, context="Note: demo on Friday.")
    await att._prefetch_task
    assert att.attendant.update == new and att.attendant.brain.update == new
    assert att.router.answers.today == "Today, Ada is on holiday prep."
    assert "Today, Ada is on holiday prep." in att._voice_cache  # the new clip is voiced at once
    assert att.attendant.brain.context == "Note: demo on Friday." and not att.attendant.update_given


async def test_the_watcher_notices_update_and_note_changes(tmp_path, settings, monkeypatch):
    import os
    from saras import cli

    upd = tmp_path / "update.md"
    upd.write_text("Today: one thing.\n", encoding="utf-8")
    calls = []

    class Att:
        def refresh(self, update=None, context=None):
            calls.append((update, context))

    async def fake_context(*a, **k):
        return "ctx"

    monkeypatch.setattr("saras.work.prepare.work_context", fake_context)
    task = asyncio.create_task(cli._watch_changes(settings, Att(), upd, every_s=0.05))
    await asyncio.sleep(0.1)
    upd.write_text("Today: another thing.\n", encoding="utf-8")
    os.utime(upd, ns=(upd.stat().st_atime_ns, upd.stat().st_mtime_ns + 10**9))
    await asyncio.sleep(0.2)
    settings.notes_db.parent.mkdir(parents=True, exist_ok=True)
    settings.notes_db.write_bytes(b"x")
    await asyncio.sleep(0.2)
    task.cancel()
    assert any(u and "another thing" in u for u, _ in calls)
    assert any(c == "ctx" for _, c in calls)


async def test_speaker_is_found_by_real_time_when_the_audio_clock_lags(fake, make_adapter, tmp_path):
    from saras.speech.types import SpeechSegment
    from saras.types import Caption
    a = await make_adapter()
    att = Attend(a, FakeSpeechService([]), ScriptedLLM(), a.settings, update=UPDATE, meetings_dir=tmp_path / "m")
    att._captions.append(Caption("Priya", "Saras, what's the update?", 1_798_106_709.0, 1_798_106_712.0))
    seg = SpeechSegment(b"", 1_798_106_680.0, 1_798_106_683.0)  # the audio clock is ~29 s behind
    assert att._speaker(seg, None) == "Unknown"
    assert att._speaker(seg, (1_798_106_709.2, 1_798_106_712.2)) == "Priya"


async def test_a_question_split_by_a_pause_is_routed_whole(fake, make_adapter, tmp_path, owner):
    a = await make_adapter()
    att = Attend(a, FakeSpeechService([]), ScriptedLLM(), dataclasses.replace(a.settings, quick_answers=True),
                 update=UPDATE, meetings_dir=tmp_path / "m")
    att._recent.append((100.0, "Is anything blocking"))
    text = att._route_text("Ada?", (100.5, 101.0))
    assert text == "Is anything blocking Ada?" and att.router.route(text) == "blockers"
    assert att._route_text("Ada?", (110.0, 111.0)) == "Ada?"  # too long ago: not the same question


def test_long_lines_are_never_answered_quickly(owner):
    junk = "So, can we choose those for the team? " * 8  # a long ramble, or Whisper making things up
    assert router(owner).route(junk + " Ada?") is None


async def test_saras_will_not_join_as_the_example_owner(settings):
    import pytest
    from saras.cli import attend_url
    from saras.settings import ConfigError
    from saras.types import JoinMode
    ex = dataclasses.replace(settings, owner=dataclasses.replace(settings.owner, name="Your Name"))
    with pytest.raises(ConfigError, match="example"):
        await attend_url(ex, "https://meet.google.com/abc-defg-hij", JoinMode.GUEST, tmp := __import__("pathlib").Path("u.md"), False)


def test_copied_secrets_lose_quotes_and_carriage_returns(tmp_path):
    from saras.settings import load_settings
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada"\n', encoding="utf-8")
    s = load_settings(str(cfg), env={"GEMINI_API_KEY": '"abc123"\r', "ATTENDEE_API_KEY": " k \r"}, env_file=tmp_path / ".env")
    assert s.gemini_api_key == "abc123" and s.attendee_api_key == "k"


async def test_real_time_wins_when_the_audio_clock_has_drifted(fake, make_adapter, tmp_path):
    from saras.speech.types import SpeechSegment
    from saras.types import Caption
    a = await make_adapter()
    att = Attend(a, FakeSpeechService([]), ScriptedLLM(), a.settings, update=UPDATE, meetings_dir=tmp_path / "m")
    att._captions.append(Caption("Saras (Ada's AI assistant)", "it is now merged", 1_798_117_587.0, 1_798_117_590.0))
    att._captions.append(Caption("Arjun", "Is anything blocking Ada?", 1_798_117_606.0, 1_798_117_608.0))
    seg = SpeechSegment(b"", 1_798_117_587.7, 1_798_117_589.4)  # audio clock ~18 s behind: matches Saras's caption
    assert att._speaker(seg, (1_798_117_606.3, 1_798_117_608.0)) == "Arjun"


async def test_another_speaker_beats_sarass_lingering_caption(fake, make_adapter, tmp_path):
    from saras.speech.types import SpeechSegment
    from saras.types import Caption
    a = await make_adapter()
    att = Attend(a, FakeSpeechService([]), ScriptedLLM(), a.settings, update=UPDATE, meetings_dir=tmp_path / "m")
    att._captions.append(Caption(a.settings.owner.bot_display_name, "while waiting on keys", 1_798_118_082.1, 1_798_118_086.0))
    att._captions.append(Caption("Arjun", "Is anything blocking Ada?", 1_798_118_086.4, 1_798_118_087.0))
    seg = SpeechSegment(b"", 1_798_118_069.6, 1_798_118_071.4)
    assert att._speaker(seg, (1_798_118_085.4, 1_798_118_087.2)) == "Arjun"


async def test_a_late_caption_of_the_question_does_not_stop_saras(settings):
    import time as _t
    from saras.brain.engine import Attendant
    from saras.types import Caption
    stopped = []
    att = Attendant.__new__(Attendant)
    att.is_self = lambda n: False
    att._last_other = 0; att._gap_u = None; att._barge = asyncio.Event()
    att._speaking = True; att._speak_clock = 50.0; att._speak_wall = _t.time(); att._since = {}
    att.interrupt_s = 0.5
    att._interrupt = lambda who: stopped.append(who)
    att.on_caption(Caption("Priya", "what is Ada working on today?", _t.time() - 4, _t.time() + 1))  # the question, late
    assert stopped == []
    att.on_caption(Caption("Priya", "wait, one more thing", _t.time() + 0.1, _t.time() + 2))  # really talking over Saras
    assert stopped == ["Priya"]


async def test_a_line_waits_for_its_late_caption_instead_of_being_called_sarass(fake, make_adapter, tmp_path):
    from saras.speech.types import SpeechSegment
    from saras.types import Caption
    a = await make_adapter()
    att = Attend(a, FakeSpeechService([]), ScriptedLLM(), a.settings, update=UPDATE, meetings_dir=tmp_path / "m")
    att._captions.append(Caption(a.settings.owner.bot_display_name, "waiting on keys", 1_798_118_520.0, 1_798_118_524.5))
    att.attendant.spoke_until_wall = 1_798_118_523.5
    seg = SpeechSegment(b"", 1_798_118_508.1, 1_798_118_509.6)

    async def caption_arrives():
        await asyncio.sleep(0.4)  # Meet's caption shows up after the transcription
        att._captions.append(Caption("Arjun", "Is anything blocking Ada?", 1_798_118_525.0, 1_798_118_525.0))
    asyncio.ensure_future(caption_arrives())
    assert await att._speaker_waiting(seg, (1_798_118_524.8, 1_798_118_526.3)) == "Arjun"


async def test_a_line_long_after_saras_stopped_is_not_sarass(fake, make_adapter, tmp_path):
    from saras.speech.types import SpeechSegment
    from saras.types import Caption
    a = await make_adapter()
    att = Attend(a, FakeSpeechService([]), ScriptedLLM(), a.settings, update=UPDATE, meetings_dir=tmp_path / "m")
    att._captions.append(Caption(a.settings.owner.bot_display_name, "the docs", 1_000_000_000.0, 1_000_000_010.0))
    att.attendant.spoke_until_wall = 1_000_000_003.0
    seg = SpeechSegment(b"", 1_000_000_008.0, 1_000_000_009.0)
    assert await att._speaker_waiting(seg, (1_000_000_008.0, 1_000_000_009.0), max_wait=0.3) == "Unknown"
