"""Live test against a real Meet call. Skipped unless a key and a meeting link are provided."""

import os

import pytest

from saras.meet import GoogleMeetAdapter
from saras.settings import load_settings
from saras.testcall import run_test_call
from saras.types import JoinMode

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not (os.environ.get("ATTENDEE_API_KEY") and os.environ.get("SARAS_TEST_MEET_URL")),
        reason="needs ATTENDEE_API_KEY and SARAS_TEST_MEET_URL (a Meet link you control)",
    ),
]


async def test_live_signed_in_call(tmp_path):
    settings = load_settings()
    adapter = GoogleMeetAdapter(settings)
    try:
        res = await run_test_call(
            settings, adapter, os.environ["SARAS_TEST_MEET_URL"], JoinMode.SIGNED_IN,
            seconds=30, out=tmp_path / "live.wav", echo=print,
        )
    finally:
        await adapter.client.close()
    assert res.recorded_seconds > 0
