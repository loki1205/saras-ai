"""Story 7: the CLI controls, the "update ready" email, the daemon's runner and the real server."""

import asyncio
import dataclasses

import aiohttp

from saras.auto.model import Meeting
from saras.auto.notices import make_update_notifier
from saras.auto.runner import RealRunner
from saras.cli import build_parser
from saras.control import ControlServer, NoCurrentCall, call_control
from saras.web.app import WebContext
from saras.web.server import HOST, WebServer
from saras.auto.store import JobStore
from tests.fake_smtp import FakeSMTP
from tests.fakes_auto import BASE
from tests.test_live_control import finish, start
import pytest


def test_cli_commands_parse():
    for c in ("pause", "resume", "stop-notes", "leave"):
        assert build_parser().parse_args([c]).command == c


async def test_cli_controls_reach_the_running_meeting(fake, make_adapter, tmp_path):
    att, run = await start(fake, make_adapter, tmp_path)
    ctl = ControlServer(att.session, att.settings, live=att.live)
    await ctl.start("https://meet.google.com/abc-defg-hij")
    try:
        await call_control(att.settings, "POST", "/pause")
        assert att.live.paused and att.adapter.muted
        await call_control(att.settings, "POST", "/resume")
        assert not att.live.paused
        await call_control(att.settings, "POST", "/stop-notes")
        assert att.live.notes_stopped and "Saras has stopped taking notes." in fake.last_bot.chats
        await call_control(att.settings, "POST", "/leave")
    finally:
        await ctl.stop()
    rec = await asyncio.wait_for(run, 5)
    assert rec.end_reason.startswith("asked to leave") and "from the command line" in " ".join(rec.control_log)
    with pytest.raises(NoCurrentCall):
        await call_control(att.settings, "POST", "/pause")


async def test_pause_over_the_control_channel_needs_a_meeting_saras_takes_part_in(fake, make_adapter, tmp_path):
    from saras.session import CallSession
    a = await make_adapter()
    s = CallSession(a, a.settings, announce=False)
    ctl = ControlServer(s, a.settings)  # `saras join`: no live service
    await ctl.start()
    try:
        with pytest.raises(RuntimeError, match="only in this call to listen"):
            await call_control(a.settings, "POST", "/pause")
    finally:
        await ctl.stop()


async def test_update_ready_email_has_the_text_and_the_link(settings):
    smtp = FakeSMTP(password="pw")
    await smtp.start()
    try:
        s = dataclasses.replace(settings, gmail_address="saras@example.com", gmail_app_password="pw",
                                smtp_host="127.0.0.1", smtp_port=smtp.port, ui_port=8787)
        m = Meeting("m1", "Standup", "https://meet.google.com/abc-defg-hij", BASE, BASE + 900)
        assert await make_update_notifier(s)(m, "Yesterday: login fix. Today: CI.") is True
    finally:
        await smtp.stop()
    msg = smtp.messages[0]
    body = msg.get_content()
    assert "update ready" in msg["Subject"].lower() and "Standup" in msg["Subject"] and msg["To"] == "ada@example.com"
    assert "Yesterday: login fix. Today: CI." in body and "http://localhost:8787/#/update" in body


async def test_update_ready_email_is_skipped_without_gmail(settings):
    m = Meeting("m1", "Standup", "u", BASE, BASE + 900)
    assert await make_update_notifier(settings)(m, "text") is False


async def test_runner_sends_the_email_after_preparing(settings, monkeypatch, tmp_path):
    sent = []

    async def notifier(m, text):
        sent.append((m.title, text))
        return True

    s = dataclasses.replace(settings, update_path=tmp_path / "update.md")
    r = RealRunner(s, update_notifier=notifier)
    from saras.work.prepare import Prepared

    async def fake_prepare(m, force):
        s.update_path.write_text("Yesterday: fixed login.\n", encoding="utf-8")
        return Prepared(s.update_path, "x", True)

    monkeypatch.setattr(r, "_prepare", fake_prepare)
    await r.prepare(Meeting("m1", "Standup", "u", BASE, BASE + 900))
    assert sent == [("Standup", "Yesterday: fixed login.")]

    async def kept(m, force):
        return Prepared(s.update_path, "x", False, kept_edit=True)

    monkeypatch.setattr(r, "_prepare", kept)
    await r.prepare(Meeting("m1", "Standup", "u", BASE, BASE + 900))
    assert len(sent) == 1  # an update the owner edited is not announced again


async def test_the_server_listens_on_localhost_only(settings, tmp_path):
    ctx = WebContext(settings, JobStore(":memory:"), ui_dir=tmp_path / "none")
    web = WebServer(ctx, 0)
    port = await web.start()
    try:
        assert HOST == "127.0.0.1"
        sockets = web._server.servers[0].sockets
        assert all(sk.getsockname()[0] == "127.0.0.1" for sk in sockets)
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/api/status") as r:
                assert r.status == 200 and (await r.json())["owner"]["name"] == "Ada Example"
    finally:
        await web.stop()
    assert web._task.done()


def test_the_live_runner_has_no_live_control_between_meetings(settings):
    assert RealRunner(settings).live is None
