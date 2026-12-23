import asyncio
import os
import wave

import pytest

from saras.cli import build_parser, main
from saras.control import ControlServer, NoCurrentCall, call_control
from saras.session import CallSession
from saras.testcall import run_test_call
from saras.types import JoinMode
from saras.wav import write_wav
from tests.conftest import MEET
from tests.fake_attendee import sine_pcm


async def test_test_call_end_to_end(fake, make_adapter, tmp_path):
    a = await make_adapter()
    lines = []

    async def captions():
        await asyncio.sleep(0.3)
        fake.add_caption("Bob", "Hi Saras", 1000)

    task = asyncio.create_task(captions())
    out = tmp_path / "meeting.wav"
    res = await run_test_call(a.settings, a, MEET, JoinMode.SIGNED_IN, seconds=2, out=out, echo=lines.append)
    await task
    with wave.open(str(out)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        assert abs(w.getnframes() / 16000 - 2.0) < 0.01
    assert res.recorded_seconds == pytest.approx(2.0, abs=0.01)
    assert res.spoke_seconds == pytest.approx(1.0)
    assert len(fake.output_pcm()) == 32000  # the beep went into the call
    assert fake.last_bot.left and res.end_reason == "test-call finished"
    assert any("Bob: Hi Saras" in l for l in lines)
    assert res.captions == 1


async def test_test_call_plays_given_wav_resampled(fake, make_adapter, tmp_path):
    a = await make_adapter()
    wav = tmp_path / "in.wav"
    import wave as w

    with w.open(str(wav), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(8000)
        f.writeframes(sine_pcm(500, rate=8000))
    res = await run_test_call(a.settings, a, MEET, JoinMode.SIGNED_IN, seconds=0.5, wav=wav,
                              out=tmp_path / "o.wav", echo=lambda *_: None)
    assert res.spoke_seconds == pytest.approx(0.5, abs=0.01)
    assert len(fake.output_pcm()) == 16000


async def test_say_and_leave_via_control_channel(fake, make_adapter, tmp_path):
    a = await make_adapter()
    s = CallSession(a, a.settings)
    ctl = ControlServer(s, a.settings)
    await s.start(MEET)
    await ctl.start(MEET)
    await s.wait_joined(5)
    wav = tmp_path / "hi.wav"
    write_wav(wav, sine_pcm(400))
    res = await call_control(a.settings, "POST", "/say", {"path": str(wav)})
    assert res["ok"]
    await asyncio.sleep(0.1)
    assert len(fake.output_pcm()) == 12800
    with pytest.raises(RuntimeError):
        await call_control(a.settings, "POST", "/say", {"path": str(tmp_path / "missing.wav")})
    await call_control(a.settings, "POST", "/leave")
    assert s.closed.is_set() and fake.last_bot.left
    await ctl.stop()
    with pytest.raises(NoCurrentCall):
        await call_control(a.settings, "POST", "/leave")


async def test_control_rejects_bad_token(fake, make_adapter):
    import aiohttp

    a = await make_adapter()
    s = CallSession(a, a.settings)
    ctl = ControlServer(s, a.settings)
    await ctl.start(MEET)
    async with aiohttp.ClientSession() as http:
        async with http.post(f"http://127.0.0.1:{ctl.port}/leave", headers={"X-Saras-Token": "nope"}) as r:
            assert r.status == 403
    await ctl.stop()
    await a.audio.stop()


def test_parser_commands():
    p = build_parser()
    assert p.parse_args(["join", MEET, "--guest"]).guest
    assert p.parse_args(["test-call", MEET, "--seconds", "5"]).seconds == 5
    assert p.parse_args(["say", "a.wav"]).command == "say"
    assert p.parse_args(["attendee", "up"]).action == "up"


def test_cli_reports_missing_config(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["--config", str(tmp_path / "none.toml"), "leave"]) == 1
    assert "saras.example.toml" in capsys.readouterr().err


def test_cli_leave_without_call(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "s"))
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada"\n', encoding="utf-8")
    assert main(["--config", str(cfg), "leave"]) == 1
    assert "No call in progress" in capsys.readouterr().err
