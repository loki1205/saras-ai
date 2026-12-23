import dataclasses
import json

import pytest

from saras.brain.llm import ScriptedLLM
from saras.briefing import outbox
from saras.briefing.service import deliver
from saras.cli import main
from tests.briefing_fixtures import sample_record
from tests.fake_smtp import FakeSMTP

PW = "app-password-123"
REPLY = {"summary": ["Fixed login."], "needs_you": [], "action_items": [], "glosses": []}


@pytest.fixture
async def smtp():
    s = FakeSMTP(password=PW)
    await s.start()
    yield s
    await s.stop()


@pytest.fixture
def ms(settings, smtp):
    return dataclasses.replace(settings, gmail_address="saras@example.com", gmail_app_password=PW,
                               briefing_to="owner@example.net", smtp_host="127.0.0.1", smtp_port=smtp.port)


def make_meeting(settings):
    path = sample_record().save(settings.meetings_dir)
    (settings.meetings_dir / f"{path.stem}.wav").write_bytes(b"RIFF")  # audio next to the record
    (settings.meetings_dir / "20200101-000000-other.json").write_text("{}", encoding="utf-8")
    return path


async def test_deliver_sends_then_deletes_meeting_data_but_keeps_briefing(ms, smtp):
    path = make_meeting(ms)
    saved = await deliver(ms, path, ScriptedLLM([REPLY]))
    assert saved.sent and len(smtp.messages) == 1
    assert not path.exists() and not path.with_suffix(".wav").exists()
    assert (ms.meetings_dir / "20200101-000000-other.json").exists()  # only this meeting's files
    assert outbox.load(ms, path.stem).sent  # the briefing stays for 30 days


async def test_keep_meetings_keeps_everything(ms):
    ms = dataclasses.replace(ms, keep_meetings=True)
    path = make_meeting(ms)
    await deliver(ms, path, ScriptedLLM([REPLY]))
    assert path.exists() and path.with_suffix(".wav").exists()


async def test_failed_send_keeps_data_and_resend_works(ms, smtp):
    smtp.fail_first = 10**6
    short = dataclasses.replace(ms, briefing_retry_minutes=0)
    path = make_meeting(short)
    saved = await deliver(short, path, ScriptedLLM([REPLY]))
    assert not saved.sent and path.exists() and saved.dir.joinpath("briefing.html").exists()
    smtp.fail_first = 0
    from saras.briefing.service import ensure_briefing, send_saved
    again = await ensure_briefing(short, "latest", None)  # no LLM needed: already built
    assert await send_saved(short, again)
    assert len(smtp.messages) == 1 and not path.exists()


async def test_no_mail_settings_saves_locally(settings):
    path = make_meeting(settings)
    saved = await deliver(settings, path, ScriptedLLM([REPLY]))
    assert not saved.sent and "GMAIL_ADDRESS" in saved.status["last_error"] and path.exists()


def cli_setup(ms, tmp_path, monkeypatch, smtp):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada Example"\nemail = "ada@example.com"\n'
                   f'[briefing]\nsmtp_host = "127.0.0.1"\nsmtp_port = {smtp.port}\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SARAS_STATE_DIR", str(ms.state_dir))
    monkeypatch.setenv("GMAIL_ADDRESS", "saras@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", PW)
    return ["--config", str(cfg)]


async def test_cli_show_and_resend(ms, smtp, tmp_path, monkeypatch, capsys):
    import asyncio
    path = make_meeting(ms)
    await deliver(dataclasses.replace(ms, gmail_address=""), path, ScriptedLLM([REPLY]))  # saved, not sent
    c = cli_setup(ms, tmp_path, monkeypatch, smtp)

    def run(*a):
        return asyncio.get_running_loop().run_in_executor(None, main, c + list(a))

    assert await run("briefing", "show", path.stem[:8]) == 0
    out = capsys.readouterr().out
    assert "Subject: Saras: Daily standup · 2 need you" in out and "NEEDS YOU" in out
    assert await run("briefing", "resend", "latest") == 0
    assert len(smtp.messages) == 1 and smtp.messages[0]["To"] == "ada@example.com"  # falls back to owner email
    assert not path.exists()


async def test_after_attend_sends_briefing(ms, smtp, monkeypatch, capsys):
    from saras import cli
    monkeypatch.setattr("saras.brain.llm.GeminiLLM", lambda *a, **k: ScriptedLLM([REPLY]))
    path = make_meeting(ms)
    ms = dataclasses.replace(ms, gemini_api_key="k")
    await cli._send_briefing(ms, path)
    assert "Briefing sent to owner@example.net" in capsys.readouterr().out and len(smtp.messages) == 1
