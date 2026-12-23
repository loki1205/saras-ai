import logging
import os
import stat

import pytest

from saras.auto import gcal
from saras.auto.gcal import CalendarError, GoogleCalendar, parse_event
from saras.settings import ConfigError
import dataclasses
from tests.fake_google import ACCESS, CODE, REFRESH, FakeGoogle, event


def test_meet_link_from_hangout_conference_location_and_description():
    assert parse_event(event(meet="https://meet.google.com/abc-defg-hij")).url == "https://meet.google.com/abc-defg-hij"
    e = event(meet="", conferenceData={"entryPoints": [{"entryPointType": "video", "uri": "https://meet.google.com/xyz-abcd-efg"}]})
    assert parse_event(e).url == "https://meet.google.com/xyz-abcd-efg"
    assert parse_event(event(meet="", location="Room 1, https://meet.google.com/aaa-bbbb-ccc")).url.endswith("aaa-bbbb-ccc")
    assert parse_event(event(meet="", description="<a>https://meet.google.com/aaa-bbbb-ccc?authuser=0</a>")).url.endswith("aaa-bbbb-ccc")


def test_zoom_and_teams_links_are_other_platforms():
    z = parse_event(event(meet="", location="https://us02web.zoom.us/j/123456789?pwd=x"))
    assert (z.url, z.other) == ("", "Zoom")
    t = parse_event(event(meet="", description="Join: https://teams.microsoft.com/l/meetup-join/abc"))
    assert (t.url, t.other) == ("", "Teams")


def test_event_without_a_link_has_neither():
    e = parse_event(event(meet=""))
    assert e.url == "" and e.other == ""


def test_times_are_converted_to_epoch_from_any_offset():
    a = parse_event(event(start="2026-12-23T10:00:00+01:00", end="2026-12-23T10:30:00+01:00"))
    b = parse_event(event(start="2026-12-23T14:30:00+05:30", end="2026-12-23T15:00:00+05:30"))
    c = parse_event(event(start="2026-12-23T09:00:00Z", end="2026-12-23T09:30:00Z"))
    assert a.start == b.start == c.start and a.end - a.start == 1800


def test_all_day_events_are_ignored_but_cancelled_ones_kept():
    assert parse_event({"id": "x", "start": {"date": "2026-12-23"}, "end": {"date": "2026-12-24"}}) is None
    c = parse_event({"id": "x", "status": "cancelled"})
    assert c.cancelled


def test_saras_response_is_read():
    assert parse_event(event(response="needsAction")).response == "needsAction"
    assert parse_event(event(organizer={"self": True}, attendees=[])).response == "accepted"


@pytest.fixture
async def google(tmp_path, settings):
    g = FakeGoogle()
    await g.start()
    s = dataclasses.replace(settings, google_client_file=str(g.client_file(tmp_path / "client.json")))
    s.google_token_file.parent.mkdir(parents=True, exist_ok=True)
    gcal._save_token(s.google_token_file, REFRESH)
    yield g, s
    await g.stop()


async def test_list_events_pages_and_uses_a_refreshed_access_token(google):
    g, s = google
    g.events = [event(f"e{i}") for i in range(5)]
    g.page_size = 2
    cal = GoogleCalendar(s, base_url=g.url)
    try:
        items = await cal.list_events(1.0, 2e9)
    finally:
        await cal.close()
    assert [e["id"] for e in items] == [f"e{i}" for i in range(5)]
    assert g.list_queries[0]["singleEvents"] == "true" and g.list_queries[0]["showDeleted"] == "true"
    assert len([f for f in g.token_forms if f["grant_type"] == "refresh_token"]) == 1  # the access token was reused


async def test_accept_sets_only_saras_response(google):
    g, s = google
    g.events = [event("e1")]
    cal = GoogleCalendar(s, base_url=g.url)
    try:
        await cal.accept(parse_event(g.events[0]))
    finally:
        await cal.close()
    eid, body = g.patches[0]
    by = {a["email"]: a["responseStatus"] for a in body["attendees"]}
    assert eid == "e1" and by == {"boss@example.com": "accepted", "saras@example.com": "accepted"}


async def test_errors_never_contain_tokens_and_logs_stay_clean(google, caplog):
    g, s = google
    g.fail_events = 1
    cal = GoogleCalendar(s, base_url=g.url)
    caplog.set_level(logging.DEBUG)
    try:
        with pytest.raises(CalendarError) as ei:
            await cal.list_events(1.0, 2e9)
    finally:
        await cal.close()
    text = str(ei.value) + caplog.text
    assert ACCESS not in text and REFRESH not in text and "client-secret" not in text


async def test_bad_refresh_token_is_reported_without_it(google):
    g, s = google
    gcal._save_token(s.google_token_file, "wrong-token-XYZ")
    cal = GoogleCalendar(s, base_url=g.url)
    try:
        with pytest.raises(CalendarError) as ei:
            await cal.list_events(1.0, 2e9)
    finally:
        await cal.close()
    assert "wrong-token-XYZ" not in str(ei.value)


async def test_not_connected_says_how_to_connect(settings, tmp_path):
    g = FakeGoogle()
    await g.start()
    try:
        s = dataclasses.replace(settings, google_client_file=str(g.client_file(tmp_path / "c.json")))
        cal = GoogleCalendar(s, base_url=g.url)
        with pytest.raises(ConfigError, match="saras calendar connect"):
            await cal.list_events(1.0, 2e9)
        await cal.close()
    finally:
        await g.stop()


async def test_connect_runs_the_desktop_flow_and_keeps_a_private_refresh_token(tmp_path, settings):
    import aiohttp

    g = FakeGoogle()
    await g.start()
    try:
        s = dataclasses.replace(settings, google_client_file=str(g.client_file(tmp_path / "c.json")))
        seen = {}

        def browser(url: str) -> None:
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(url).query)
            seen.update({k: v[0] for k, v in q.items()})

            async def hit():
                async with aiohttp.ClientSession() as http:
                    await http.get(q["redirect_uri"][0], params={"code": CODE, "state": q["state"][0]})
            import asyncio
            asyncio.get_running_loop().create_task(hit())

        await gcal.connect(s, open_browser=browser, say=lambda _t: None, timeout=10)
        assert seen["code_challenge_method"] == "S256" and seen["scope"] == gcal.SCOPE
        assert gcal._load_token(s.google_token_file) == REFRESH
        if os.name == "posix":  # Windows has no Unix permission bits
            assert stat.S_IMODE(s.google_token_file.stat().st_mode) == 0o600
        assert g.token_forms[0]["code_verifier"]
    finally:
        await g.stop()


async def test_connect_rejects_a_wrong_state(tmp_path, settings):
    import asyncio

    import aiohttp

    g = FakeGoogle()
    await g.start()
    try:
        s = dataclasses.replace(settings, google_client_file=str(g.client_file(tmp_path / "c.json")))

        def browser(url: str) -> None:
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(url).query)

            async def hit():
                async with aiohttp.ClientSession() as http:
                    r = await http.get(q["redirect_uri"][0], params={"code": CODE, "state": "forged"})
                    assert r.status == 400
            asyncio.get_running_loop().create_task(hit())

        with pytest.raises(CalendarError, match="Timed out"):
            await gcal.connect(s, open_browser=browser, say=lambda _t: None, timeout=0.5)
        assert not s.google_token_file.exists()
    finally:
        await g.stop()


def test_missing_client_file_is_a_config_error(settings):
    with pytest.raises(ConfigError, match="SARAS_GOOGLE_CLIENT_FILE"):
        settings.require_google_client()
