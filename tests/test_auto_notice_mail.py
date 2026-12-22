"""The skip notice goes out through Story 5's Gmail sender (a fake SMTP server)."""

import dataclasses

from saras.auto.model import Meeting, SKIP_CONFLICT, SKIPPED
from saras.auto.notices import make_notifier
from tests.fake_smtp import FakeSMTP
from tests.fakes_auto import BASE


async def test_skip_notice_is_emailed_to_the_owner(settings):
    smtp = FakeSMTP(password="app-pw-1")
    await smtp.start()
    try:
        s = dataclasses.replace(settings, gmail_address="saras@example.com", gmail_app_password="app-pw-1",
                                smtp_host="127.0.0.1", smtp_port=smtp.port)
        m = Meeting("cal-x", "Design review", "https://meet.google.com/abc-defg-hij", BASE, BASE + 1800, state=SKIPPED,
                    skip_kind=SKIP_CONFLICT, reason="It overlaps 'Planning', which starts first; Saras attends one meeting at a time.")
        assert await make_notifier(s)(m) is True
    finally:
        await smtp.stop()
    msg = smtp.messages[0]
    assert "Design review" in msg["Subject"] and msg["To"] == "ada@example.com"
    assert "overlaps" in msg.get_content()
