import asyncio
import json
import os

import pytest

from saras.brain.attend import Attend, read_text
from saras.brain.llm import ScriptedLLM
from saras.speech.fake import FakeSpeechService, tone
from saras.types import JoinMode
from tests.conftest import MEET
from tests.test_echo import chunks, quiet


def decider(system, prompt):
    if system.startswith("You check a reply"):
        return {"commits": False}
    last = prompt.split("## Transcript so far (latest last)\n")[1].split("\n\nChoose")[0].splitlines()[-1]
    if "update" in last:
        return {"action": "speak", "reply": "Ada finished the login fix yesterday. Ada is on CI today.", "gave_update": True}
    return {"action": "silent"}


async def test_attend_runs_a_meeting_end_to_end(fake, make_adapter, tmp_path):
    fake.audio_script = chunks(tone(1000) + quiet(900) + tone(1000) + quiet(3000))
    a = await make_adapter()
    speech = FakeSpeechService(["Morning everyone, let's start.", "Ada, your update?"], sentence_ms=200)
    llm = ScriptedLLM(decider)
    att = Attend(a, speech, llm, a.settings, update="Finished the login fix.", notes="", meetings_dir=tmp_path / "meetings",
                 caption_wait=0.05, gap_s=0.1, pause_s=0.2)
    run = asyncio.create_task(att.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    fake.add_caption("Bob", "morning", 0, 1200)
    fake.add_caption("Bob", "Ada, your update", 1900, 1300)
    for _ in range(300):
        await asyncio.sleep(0.05)
        if len(att.record.said) >= 2 and not att.attendant._speaking:
            break
    await att.session.close("test over")
    record = await asyncio.wait_for(run, 5)

    kinds = [s.kind for s in record.said]
    assert kinds[0] == "introduction" and "speak" in kinds
    assert "Ada finished the login fix yesterday. Ada is on CI today." in speech.spoken
    assert len(fake.output_pcm()) > 6400  # Saras's voice reached the call
    assert [u.speaker for u in record.transcript][:2] == ["Bob", "Bob"]
    # the record was written at the end, and the cost was counted
    data = json.loads(att.record_path.read_text(encoding="utf-8"))
    assert data["end_reason"] == "test over" and data["transcript"][1]["text"] == "Ada, your update?"
    assert data["cost"]["requests"] >= 2 and data["cost"]["usd"] > 0
    assert any(s["latency_s"] is not None for s in data["said"])


async def test_record_is_written_even_when_the_call_fails(fake, make_adapter, tmp_path):
    a = await make_adapter()
    att = Attend(a, FakeSpeechService(), ScriptedLLM(), a.settings, meetings_dir=tmp_path / "m")
    run = asyncio.create_task(att.run(MEET))
    await asyncio.wait_for(att.session.joined.wait(), 5)
    run.cancel()
    await asyncio.gather(run, return_exceptions=True)
    assert att.record_path and att.record_path.is_file()
    assert json.loads(att.record_path.read_text(encoding="utf-8"))["end_reason"]


def test_read_text(tmp_path):
    f = tmp_path / "update.md"
    f.write_text("hello", encoding="utf-8")
    assert read_text(f) == "hello" and read_text(tmp_path / "missing.md") == "" and read_text(None) == ""


def test_attend_command_parses():
    from saras.cli import build_parser
    args = build_parser().parse_args(["attend", "https://meet.google.com/a-b-c", "--guest", "--update", "u.md"])
    assert args.command == "attend" and args.guest and str(args.update) == "u.md"


def test_attend_needs_the_gemini_key(tmp_path, monkeypatch, capsys):
    from saras.cli import main
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname="Ada"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ATTENDEE_API_KEY", "k")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert main(["--config", str(cfg), "attend", "https://meet.google.com/a-b-c"]) == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().err


@pytest.mark.live
@pytest.mark.skipif(not (os.environ.get("GEMINI_API_KEY") and os.environ.get("ATTENDEE_API_KEY") and os.environ.get("SARAS_TEST_MEET_URL")),
                    reason="needs GEMINI_API_KEY, ATTENDEE_API_KEY and SARAS_TEST_MEET_URL")
def test_live_attend_a_real_standup():
    """`saras attend $SARAS_TEST_MEET_URL --guest` against a real call; reports reply latency and cost."""
    from saras.cli import main
    assert main(["attend", os.environ["SARAS_TEST_MEET_URL"], "--guest", "--local"]) == 0


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs GEMINI_API_KEY")
async def test_live_gemini_returns_a_valid_decision(owner):
    from saras.brain.brain import Action, Brain, BrainState
    from saras.brain.llm import GeminiLLM
    from saras.brain.record import MeetingRecord
    from saras.speech.types import Utterance
    r = MeetingRecord(owner=owner.name)
    r.add_utterance(Utterance("Bob", "Ada, can you give us your update?", "en", 0, 3))
    llm = GeminiLLM(os.environ["GEMINI_API_KEY"], os.environ.get("SARAS_TEST_GEMINI_MODEL", "gemini-2.5-flash"))
    try:
        d = await Brain(llm, owner, update="Finished the login fix. Working on CI.").decide(r, BrainState())
    finally:
        await llm.close()
    assert d.action is Action.SPEAK and "Ada" in d.reply
