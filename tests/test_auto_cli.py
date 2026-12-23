from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from saras.auto import commands
from saras.auto.model import DONE, SKIP_USER, SKIPPED
from saras.auto.notices import make_notifier, notice_text
from saras.auto.store import JobStore
from saras.cli import build_parser, main
from saras.settings import load_settings
from tests.fakes_auto import BASE

NOW = datetime(2026, 12, 23, 8, 0, tzinfo=timezone.utc)
URL = "https://meet.google.com/abc-defg-hij"


def cli_setup(tmp_path, monkeypatch, extra=""):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada Example"\ntime_zone = "Asia/Kolkata"\ndisplay_names = ["Ada"]\n' + extra, encoding="utf-8")
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    return ["--config", str(cfg)]


def test_parser_has_the_story_6_commands():
    p = build_parser()
    assert p.parse_args(["daemon", "--local"]).local
    assert p.parse_args(["schedule", URL, "10:30", "--minutes", "45"]).minutes == 45
    assert p.parse_args(["skip", "next"]).meeting == "next"
    assert p.parse_args(["calendar", "connect"]).calendar_command == "connect"
    assert p.parse_args(["upcoming"]).command == "upcoming"


def test_schedule_converts_the_owner_time_zone_and_builds_the_timeline(settings):
    store = JobStore(":memory:")
    m = commands.schedule_meeting(settings, store, URL, "2026-12-24T10:00", NOW)  # Europe/Oslo = UTC+1
    assert m.start == datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc).timestamp()
    assert m.source == "manual" and m.end - m.start == 3600
    assert {j.kind: m.start - j.due for j in store.jobs_of(m.id)} == {"prepare": 3600, "warm": 180, "join": 0}


def test_schedule_hh_mm_is_the_next_time_it_is_that(settings):
    store = JobStore(":memory:")
    m = commands.schedule_meeting(settings, store, URL, "07:00", NOW)  # 09:00 in Oslo already: tomorrow 07:00
    assert datetime.fromtimestamp(m.start, ZoneInfo("Europe/Oslo")).strftime("%d %H:%M") == "24 07:00"


def test_schedule_rejects_zoom_and_bad_times(settings):
    store = JobStore(":memory:")
    with pytest.raises(ValueError, match="Google Meet"):
        commands.schedule_meeting(settings, store, "https://acme.zoom.us/j/123", "10:00", NOW)
    with pytest.raises(ValueError, match="HH:MM"):
        commands.schedule_meeting(settings, store, URL, "tomorrow", NOW)


def test_a_scheduled_meeting_that_overlaps_is_marked_skipped(settings):
    store = JobStore(":memory:")
    commands.schedule_meeting(settings, store, URL, "2026-12-24T10:00", NOW)
    m = commands.schedule_meeting(settings, store, "https://meet.google.com/xyz-abcd-efg", "2026-12-24T10:30", NOW)
    assert m.state == SKIPPED and "overlaps" in m.reason


def test_skip_by_code_title_and_next(settings):
    store = JobStore(":memory:")
    a = commands.schedule_meeting(settings, store, URL, "2026-12-24T10:00", NOW)
    b = commands.schedule_meeting(settings, store, "https://meet.google.com/xyz-abcd-efg", "2026-12-24T12:00", NOW)
    now = NOW.timestamp()
    assert commands.skip_meeting(store, "next", now).id == a.id
    got = store.get_meeting(a.id)
    assert got.state == SKIPPED and got.skip_kind == SKIP_USER and store.jobs_of(a.id) == []
    assert commands.skip_meeting(store, commands.short(b.id), now).id == b.id
    with pytest.raises(ValueError, match="already skipped"):
        commands.skip_meeting(store, a.id, now)
    with pytest.raises(ValueError, match="No upcoming meeting matches"):
        commands.skip_meeting(store, "nothing", now)


def test_upcoming_lists_meetings_with_times_and_reasons(settings):
    store = JobStore(":memory:")
    commands.schedule_meeting(settings, store, URL, "2026-12-24T10:00", NOW)
    commands.schedule_meeting(settings, store, "https://meet.google.com/xyz-abcd-efg", "2026-12-24T10:30", NOW)
    text = "\n".join(commands.upcoming_lines(settings, store, NOW.timestamp()))
    assert "Thu 24 Dec 10:00" in text and "will join" in text and "prepare 09:00" in text
    assert "skipped" in text and "overlaps" in text


def test_cli_schedule_upcoming_skip_roundtrip(tmp_path, monkeypatch, capsys):
    c = cli_setup(tmp_path, monkeypatch)
    assert main(c + ["schedule", URL, "2099-01-05T10:00"]) == 0
    assert "Scheduled" in capsys.readouterr().out
    assert main(c + ["upcoming"]) == 0
    assert "Mon 05 Jan 10:00" in capsys.readouterr().out
    assert main(c + ["skip", "next"]) == 0
    assert "will not attend" in capsys.readouterr().out
    assert main(c + ["skip", "next"]) == 1  # nothing left
    assert "no upcoming meeting" in capsys.readouterr().err.lower()


def test_cli_schedule_rejects_a_zoom_link(tmp_path, monkeypatch, capsys):
    c = cli_setup(tmp_path, monkeypatch)
    assert main(c + ["schedule", "https://acme.zoom.us/j/1", "10:00"]) == 1
    assert "Google Meet" in capsys.readouterr().err


def test_cli_upcoming_when_empty(tmp_path, monkeypatch, capsys):
    c = cli_setup(tmp_path, monkeypatch)
    assert main(c + ["upcoming"]) == 0
    assert "No meetings are scheduled" in capsys.readouterr().out


def test_calendar_connect_without_a_client_file_says_what_to_do(tmp_path, monkeypatch, capsys):
    c = cli_setup(tmp_path, monkeypatch)
    monkeypatch.delenv("SARAS_GOOGLE_CLIENT_FILE", raising=False)
    assert main(c + ["calendar", "connect"]) == 1
    assert "SARAS_GOOGLE_CLIENT_FILE" in capsys.readouterr().err


def test_calendar_settings_load(tmp_path):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "A"\n[calendar]\npoll_minutes = 2\nprepare_lead_minutes = 45\nwarm_lead_minutes = 4\nlate_start_minutes = 5\ncalendar_id = "x@y.com"\n', encoding="utf-8")
    s = load_settings(cfg, env={"SARAS_GOOGLE_CLIENT_FILE": "/tmp/c.json"}, env_file=tmp_path / "none")
    assert (s.calendar_poll_minutes, s.prepare_lead_minutes, s.warm_lead_minutes, s.late_start_minutes, s.calendar_id) == (2, 45, 4, 5, "x@y.com")
    assert s.google_client_file == "/tmp/c.json"
    plain = tmp_path / "plain.toml"
    plain.write_text('[owner]\nname = "A"\n', encoding="utf-8")
    d = load_settings(plain, env={}, env_file=tmp_path / "none")
    assert (d.calendar_poll_minutes, d.prepare_lead_minutes, d.warm_lead_minutes, d.late_start_minutes) == (5, 60, 3, 10)


async def test_notice_texts_say_what_and_why(settings):
    store = JobStore(":memory:")
    commands.schedule_meeting(settings, store, URL, "2026-12-24T10:00", NOW)
    b = commands.schedule_meeting(settings, store, "https://meet.google.com/xyz-abcd-efg", "2026-12-24T10:30", NOW)
    subject, body = notice_text(settings, b)
    assert "skipped" in subject and "overlaps another meeting" in subject
    assert "Why: It overlaps" in body and "xyz-abcd-efg" in body and settings.owner.name in body


async def test_notifier_sends_through_the_sender_and_stays_quiet_without_gmail(settings):
    store = JobStore(":memory:")
    commands.schedule_meeting(settings, store, URL, "2026-12-24T10:00", NOW)
    b = commands.schedule_meeting(settings, store, "https://meet.google.com/xyz-abcd-efg", "2026-12-24T10:30", NOW)
    sent = []

    async def send(s, subject, body):
        sent.append(subject)
        return True

    assert await make_notifier(settings, send)(b) is False and sent == []  # Gmail not set up
    import dataclasses
    ready = dataclasses.replace(settings, gmail_address="saras@example.com", gmail_app_password="pw")
    assert await make_notifier(ready, send)(b) is True and len(sent) == 1
