import dataclasses
import logging

import pytest

from saras.brain.llm import ScriptedLLM
from saras.briefing import outbox
from saras.briefing.builder import build_briefing
from saras.briefing.sender import SendError, send_once, send_with_retries
from saras.settings import ConfigError
from tests.briefing_fixtures import sample_record
from tests.fake_smtp import FakeSMTP

PW = "app-password-123"


@pytest.fixture
async def smtp():
    s = FakeSMTP(password=PW)
    await s.start()
    yield s
    await s.stop()


@pytest.fixture
def mail_settings(settings, smtp):
    return dataclasses.replace(settings, gmail_address="saras@example.com", gmail_app_password=PW,
                               briefing_to="owner@example.net", smtp_host="127.0.0.1", smtp_port=smtp.port)


async def saved_briefing(settings, record=None):
    r = record or sample_record(hindi=True)
    b = await build_briefing(r, ScriptedLLM([{"summary": ["Fixed login."]}]), settings)
    return outbox.save(settings, "m1", r, b)


async def test_sends_html_text_and_transcript_attachment(mail_settings, smtp):
    saved = await saved_briefing(mail_settings)
    assert await send_with_retries(mail_settings, saved)
    msg = smtp.messages[0]
    assert msg["To"] == "owner@example.net" and "saras@example.com" in msg["From"]
    assert msg["Subject"] == "Saras: Daily standup · 2 need you"
    assert "Needs you" in msg.get_body(("html",)).get_content()
    assert "NEEDS YOU" in msg.get_body(("plain",)).get_content()
    att = next(msg.iter_attachments())
    assert att.get_filename() == "transcript-m1.txt"
    body = att.get_content()
    assert "शुक्रवार" in body and ">> SARAS" in body
    assert smtp.logins == [("saras@example.com", PW)]
    assert outbox.load(mail_settings, "m1").sent


async def test_retries_with_backoff_then_succeeds(mail_settings, smtp):
    smtp.fail_first = 2
    saved = await saved_briefing(mail_settings)
    sleeps = []

    async def sleep(s):
        sleeps.append(s)

    assert await send_with_retries(mail_settings, saved, sleep=sleep)
    assert sleeps == [10, 30] and len(smtp.messages) == 1
    assert saved.status["attempts"] == 3


async def test_gives_up_after_retry_window_and_keeps_briefing(mail_settings, smtp):
    smtp.fail_first = 10**6
    saved = await saved_briefing(mail_settings)
    now = [0.0]

    async def sleep(s):
        now[0] += s

    assert not await send_with_retries(mail_settings, saved, sleep=sleep, clock=lambda: now[0])
    assert now[0] <= 30 * 60 and now[0] > 20 * 60
    again = outbox.load(mail_settings, "m1")
    assert not again.sent and "421" in again.status["last_error"]
    assert again.html and again.transcript  # still on disk


async def test_bad_password_is_an_error_without_leaking_it(mail_settings, smtp, caplog):
    bad = dataclasses.replace(mail_settings, gmail_app_password="wrong-password-xyz", briefing_retry_minutes=0)
    saved = await saved_briefing(bad)
    with pytest.raises(SendError) as e:
        await __import__("asyncio").to_thread(send_once, bad, saved)
    assert "wrong-password-xyz" not in str(e.value)
    with caplog.at_level(logging.DEBUG):
        assert not await send_with_retries(bad, saved)
    assert "wrong-password-xyz" not in caplog.text and "wrong-password-xyz" not in str(saved.status)


async def test_missing_mail_settings(settings):
    saved = await saved_briefing(settings)
    with pytest.raises(ConfigError, match="GMAIL_ADDRESS"):
        await send_with_retries(settings, saved)


def test_defaults_to_owner_email(mail_settings):
    assert dataclasses.replace(mail_settings, briefing_to="").briefing_recipient == "ada@example.com"


async def test_purge_old_briefings(mail_settings):
    await saved_briefing(mail_settings)
    assert outbox.purge_old(mail_settings, now=__import__("time").time() + 29 * 86400) == []
    assert outbox.purge_old(mail_settings, now=__import__("time").time() + 31 * 86400) == ["m1"]
    assert outbox.list_ids(mail_settings) == []
