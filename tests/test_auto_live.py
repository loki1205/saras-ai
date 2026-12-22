"""Live Story 6 test: reads Saras's real Google Calendar. Skipped unless the OAuth client file is set, `saras calendar connect`
has been run, and SARAS_TEST_CALENDAR_MEET names the Meet link of a test event Saras's account is invited to (within 48 hours).
It only reads and, if the invite is still pending, accepts it."""

import dataclasses
import os
from pathlib import Path

import pytest

from saras.auto.gcal import GoogleCalendar, parse_event
from saras.auto.model import SCHEDULED
from saras.auto.store import JobStore
from saras.auto.sync import sync_calendar

CLIENT = os.environ.get("SARAS_GOOGLE_CLIENT_FILE", "")
MEET = os.environ.get("SARAS_TEST_CALENDAR_MEET", "")
TOKEN = Path(os.environ.get("SARAS_STATE_DIR", Path.home() / ".saras")) / "google-calendar-token.json"
pytestmark = [pytest.mark.live, pytest.mark.skipif(not (CLIENT and MEET and TOKEN.is_file()),
                                                   reason="needs SARAS_GOOGLE_CLIENT_FILE, SARAS_TEST_CALENDAR_MEET and `saras calendar connect`")]


async def test_live_invite_is_found_scheduled_and_accepted(settings):
    import time

    s = dataclasses.replace(settings, google_client_file=CLIENT, state_dir=TOKEN.parent)
    api = GoogleCalendar(s)
    store = JobStore(":memory:")
    try:
        await sync_calendar(s, store, api, time.time())
        found = [m for m in store.meetings() if m.url == MEET.lower() and m.state == SCHEDULED]
        assert found, "the test event was not found on Saras's calendar (is the invite there, and within 48 hours?)"
        assert found[0].accepted
        assert [j.kind for j in store.jobs_of(found[0].id)] == ["prepare", "warm", "join"]
        raw = [e for e in await api.list_events(time.time() - 3600, time.time() + 48 * 3600) if e["id"] == found[0].event_id]
        assert parse_event(raw[0]).response == "accepted"
    finally:
        await api.close()
