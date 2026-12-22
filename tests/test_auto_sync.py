import dataclasses

import pytest

from saras.auto.model import CANCELLED, JOIN, PREPARE, RUNNING, SCHEDULED, SKIP_CONFLICT, SKIP_NOT_MEET, SKIP_USER, SKIPPED, WARM
from saras.auto.store import JobStore
from saras.auto.sync import sync_calendar
from tests.fake_calendar import FakeCalendar, iso
from tests.fake_google import event
from tests.fakes_auto import BASE

H = 3600


def ev(eid, start_off, minutes=30, **kw):
    return event(eid, kw.pop("title", f"Meeting {eid}"), iso(BASE + start_off), iso(BASE + start_off + minutes * 60), **kw)


class Mail:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    async def __call__(self, m):
        self.sent.append(m.id)
        return self.ok


@pytest.fixture
def store():
    return JobStore(":memory:")


async def sync(settings, store, cal, now=BASE, mail=None):
    return await sync_calendar(settings, store, cal, now, mail)


async def test_invite_with_meet_link_gets_prepare_warm_join_and_is_accepted(settings, store):
    cal = FakeCalendar([ev("a", 70 * 60)])
    await sync(settings, store, cal)
    m = store.get_meeting("cal-a")
    assert m.state == SCHEDULED and m.url == "https://meet.google.com/abc-defg-hij" and m.accepted
    assert {j.kind: j.due for j in store.jobs_of("cal-a")} == {PREPARE: BASE + 10 * 60, WARM: BASE + 67 * 60, JOIN: BASE + 70 * 60}
    assert cal.accepted == ["a"]


async def test_second_poll_changes_nothing_and_does_not_accept_again(settings, store):
    cal = FakeCalendar([ev("a", H)])
    await sync(settings, store, cal)
    jobs = [(j.id, j.due) for j in store.jobs_of("cal-a")]
    stats = await sync(settings, store, cal, BASE + 300)
    assert [(j.id, j.due) for j in store.jobs_of("cal-a")] == jobs
    assert cal.accepted == ["a"] and not any(stats.values())


async def test_already_accepted_invites_are_not_accepted_again(settings, store):
    cal = FakeCalendar([ev("a", H, response="accepted")])
    await sync(settings, store, cal)
    assert cal.accepted == [] and store.get_meeting("cal-a").accepted


async def test_cancelled_event_drops_its_jobs(settings, store):
    cal = FakeCalendar([ev("a", H)])
    await sync(settings, store, cal)
    cal.cancel("a")
    await sync(settings, store, cal, BASE + 300)
    assert store.get_meeting("cal-a").state == CANCELLED and store.jobs_of("cal-a") == []


async def test_deleted_event_that_vanishes_is_dropped_too(settings, store):
    cal = FakeCalendar([ev("a", H)])
    await sync(settings, store, cal)
    cal.remove("a")
    await sync(settings, store, cal, BASE + 300)
    assert store.get_meeting("cal-a").state == CANCELLED


async def test_declining_drops_it(settings, store):
    cal = FakeCalendar([ev("a", H)])
    await sync(settings, store, cal)
    cal.put(ev("a", H, response="declined"))
    await sync(settings, store, cal, BASE + 300)
    assert store.get_meeting("cal-a").state == CANCELLED


async def test_moved_event_reschedules_its_jobs(settings, store):
    cal = FakeCalendar([ev("a", 2 * H)])
    await sync(settings, store, cal)
    cal.put(ev("a", 3 * H))
    stats = await sync(settings, store, cal, BASE + 300)
    assert stats["moved"] == 1
    assert {j.kind: j.due for j in store.jobs_of("cal-a")}[JOIN] == BASE + 3 * H
    assert store.get_meeting("cal-a").start == BASE + 3 * H


async def test_cancelled_event_that_comes_back_is_rescheduled(settings, store):
    cal = FakeCalendar([ev("a", H)])
    await sync(settings, store, cal)
    cal.cancel("a")
    await sync(settings, store, cal, BASE + 60)
    cal.put(ev("a", H))
    await sync(settings, store, cal, BASE + 120)
    assert store.get_meeting("cal-a").state == SCHEDULED and len(store.jobs_of("cal-a")) == 3


async def test_events_without_a_link_and_all_day_events_are_ignored(settings, store):
    cal = FakeCalendar([ev("a", H, meet=""), {"id": "b", "summary": "Holiday", "start": {"date": "2026-12-25"}, "end": {"date": "2026-12-26"}}])
    await sync(settings, store, cal)
    assert store.meetings() == []


async def test_a_meeting_under_way_is_scheduled_for_the_late_start_rule(settings, store):
    cal = FakeCalendar([ev("a", -5 * 60)])
    await sync(settings, store, cal)
    assert store.get_meeting("cal-a").state == SCHEDULED
    assert {j.kind: j.due for j in store.jobs_of("cal-a")}[JOIN] == BASE - 5 * 60


async def test_a_meeting_that_is_over_is_ignored(settings, store):
    cal = FakeCalendar([ev("a", -2 * H)])
    await sync(settings, store, cal)
    assert store.meetings() == []


async def test_overlap_attends_the_first_and_skips_the_other_with_a_notice(settings, store):
    mail = Mail()
    cal = FakeCalendar([ev("late", 2 * H + 10 * 60, title="Design review"), ev("first", 2 * H, title="Planning")])
    await sync(settings, store, cal, mail=mail)
    first, late = store.get_meeting("cal-first"), store.get_meeting("cal-late")
    assert first.state == SCHEDULED and late.state == SKIPPED and late.skip_kind == SKIP_CONFLICT
    assert "Planning" in late.reason and store.jobs_of("cal-late") == []
    assert mail.sent == ["cal-late"]
    await sync(settings, store, cal, BASE + 300, mail=mail)  # not mailed again, and not flip-flopping
    assert mail.sent == ["cal-late"] and store.get_meeting("cal-late").state == SKIPPED


async def test_back_to_back_meetings_do_not_conflict(settings, store):
    cal = FakeCalendar([ev("a", 2 * H, 30), ev("b", 2 * H + 30 * 60, 30)])
    await sync(settings, store, cal)
    assert [m.state for m in store.meetings()] == [SCHEDULED, SCHEDULED]


async def test_skipped_meeting_is_attended_again_when_the_clash_is_cancelled(settings, store):
    cal = FakeCalendar([ev("a", 2 * H), ev("b", 2 * H + 600)])
    await sync(settings, store, cal)
    cal.cancel("a")
    await sync(settings, store, cal, BASE + 300)
    assert store.get_meeting("cal-b").state == SCHEDULED and len(store.jobs_of("cal-b")) == 3


async def test_meeting_under_way_wins_over_an_earlier_listed_overlap(settings, store):
    cal = FakeCalendar([ev("a", 2 * H), ev("b", 2 * H + 600)])
    await sync(settings, store, cal)
    store.set_state("cal-b", RUNNING)  # b was already joined
    store.set_state("cal-a", SCHEDULED)
    from saras.auto.sync import resolve_conflicts
    resolve_conflicts(settings, store)
    assert store.get_meeting("cal-b").state == RUNNING and store.get_meeting("cal-a").state == SKIPPED


async def test_zoom_and_teams_are_skipped_with_one_notice(settings, store):
    mail = Mail()
    cal = FakeCalendar([ev("z", H, meet="", location="https://acme.zoom.us/j/123456789"),
                        ev("t", 2 * H, meet="", description="https://teams.microsoft.com/l/meetup-join/xyz")])
    await sync(settings, store, cal, mail=mail)
    for mid, name in (("cal-z", "Zoom"), ("cal-t", "Teams")):
        m = store.get_meeting(mid)
        assert m.state == SKIPPED and m.skip_kind == SKIP_NOT_MEET and name in m.reason and store.jobs_of(mid) == []
    await sync(settings, store, cal, BASE + 300, mail=mail)
    assert sorted(mail.sent) == ["cal-t", "cal-z"]
    assert cal.accepted == []


async def test_a_failed_notice_is_retried_at_the_next_poll(settings, store):
    mail = Mail(ok=False)
    cal = FakeCalendar([ev("z", H, meet="", location="https://acme.zoom.us/j/123456789")])
    await sync(settings, store, cal, mail=mail)
    mail.ok = True
    await sync(settings, store, cal, BASE + 300, mail=mail)
    await sync(settings, store, cal, BASE + 600, mail=mail)
    assert mail.sent == ["cal-z", "cal-z"] and store.get_meeting("cal-z").notified


async def test_skipped_by_the_owner_stays_skipped(settings, store):
    cal = FakeCalendar([ev("a", H)])
    await sync(settings, store, cal)
    store.drop_jobs("cal-a")
    store.set_state("cal-a", SKIPPED, SKIP_USER, "skipped by you")
    await sync(settings, store, cal, BASE + 300)
    assert store.get_meeting("cal-a").state == SKIPPED and store.jobs_of("cal-a") == []


async def test_failing_accept_does_not_lose_the_meeting_and_is_retried(settings, store):
    cal = FakeCalendar([ev("a", H)])
    real = cal.accept

    async def boom(e):
        raise RuntimeError("no")
    cal.accept = boom
    await sync(settings, store, cal)
    assert store.get_meeting("cal-a").state == SCHEDULED and not store.get_meeting("cal-a").accepted
    cal.accept = real
    await sync(settings, store, cal, BASE + 300)
    assert store.get_meeting("cal-a").accepted


async def test_times_in_another_time_zone_are_converted(settings, store):
    cal = FakeCalendar([event("k", "Kolkata call", "2026-12-23T14:30:00+05:30", "2026-12-23T15:00:00+05:30")])
    from datetime import datetime, timezone
    now = datetime(2026, 12, 23, 8, 0, tzinfo=timezone.utc).timestamp()
    await sync(settings, store, cal, now)
    assert store.get_meeting("cal-k").start == datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc).timestamp()
