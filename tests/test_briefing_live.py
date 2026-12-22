"""Live Story 5 test: sends one real briefing through Gmail. Skipped unless GMAIL_ADDRESS, GMAIL_APP_PASSWORD and BRIEFING_TO are set.
The summary comes from a scripted LLM, so no Gemini key is needed."""

import dataclasses
import os

import pytest

from saras.brain.llm import ScriptedLLM
from saras.briefing.service import deliver
from tests.briefing_fixtures import sample_record

NEEDED = ("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "BRIEFING_TO")
pytestmark = [pytest.mark.live, pytest.mark.skipif(not all(os.environ.get(k) for k in NEEDED), reason=f"needs {', '.join(NEEDED)}")]


async def test_live_briefing_is_sent(settings):
    s = dataclasses.replace(settings, gmail_address=os.environ["GMAIL_ADDRESS"],
                            gmail_app_password=os.environ["GMAIL_APP_PASSWORD"], briefing_to=os.environ["BRIEFING_TO"])
    path = sample_record(hindi=True).save(s.meetings_dir)
    saved = await deliver(s, path, ScriptedLLM([{"summary": ["Live test of the Saras briefing."]}]))
    assert saved.sent, saved.status
