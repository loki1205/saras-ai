import asyncio
import dataclasses

import pytest

from saras.auto.daemon import Daemon
from saras.auto.model import DONE, FAILED, RUNNING, SCHEDULED, SKIP_MISSED, SKIPPED
from saras.auto.store import JobStore
from tests.fake_calendar import FakeCalendar, iso
from tests.fake_google import event
from tests.fakes_auto import BASE, FakeClock

M = 60


class FakeRunner:
    def __init__(self, clock, hold=False, fail=()):
        self.clock, self.calls, self.hold, self.fail = clock, [], hold, set(fail)
        self.release = asyncio.Event()
        self.stopped = 0

    def log(self, what, m=None):
        self.calls.append((what, m.title if m else "", self.clock.now()))

    async def prepare(self, m):
        self.log("prepare", m)

    async def warm(self, m):
        self.log("warm", m)

    async def attend(self, m):
        self.log("attend", m)
        if "attend" in self.fail:
            raise RuntimeError("could not join")
        if self.hold:
            await self.release.wait()

    async def cool(self):
        self.log("cool")

    async def stop_current(self):
        self.stopped += 1
        self.release.set()

    def kinds(self):
        return [c[0] for c in self.calls]


def ev(eid, start_min, minutes=30, **kw):
    return event(eid, kw.pop("title", f"Meeting {eid}"), iso(BASE + start_min * M), iso(BASE + (start_min + minutes) * M), **kw)


class Mail:
    def __init__(self):
        self.sent = []

    async def __call__(self, m):
        self.sent.append((m.title, m.state, m.skip_kind))
        return True


def build(settings, events=(), runner=None, store=None, clock=None, mail=None, api=True):
    clock = clock or FakeClock()
    store = store or JobStore(":memory:")
    runner = runner or FakeRunner(clock)
    cal = FakeCalendar(list(events))
    d = Daemon(settings, store, cal if api else None, runner, clock, mail)
    return d, cal, runner, store, clock


async def run_for(d, clock, minutes, step=20):
    end = clock.now() + minutes * M
    while clock.now() < end:
        clock.advance(step)
        await d.step()
        for _ in range(10):  # let started jobs run (a held meeting stays held)
            await asyncio.sleep(0)


async def test_invite_70_minutes_ahead_everything_happens_on_time(settings):
    d, cal, runner, store, clock = build(settings, [ev("a", 70, title="Standup")])
    await d.start()
    await run_for(d, clock, 80)
    at = {k: t for k, _, t in runner.calls}
    assert at["prepare"] == pytest.approx(BASE + 10 * M, abs=20)
    assert at["warm"] == pytest.approx(BASE + 67 * M, abs=20)
    assert at["attend"] == pytest.approx(BASE + 70 * M, abs=20)
    assert runner.kinds() == ["prepare", "warm", "attend", "cool"]
    assert cal.accepted == ["a"]
    assert store.get_meeting("cal-a").state == DONE


async def test_restarting_the_daemon_keeps_the_schedule(settings, tmp_path):
    db = tmp_path / "jobs.db"
    d, cal, runner, store, clock = build(settings, [ev("a", 70)], store=JobStore(db))
    await d.start()
    await run_for(d, clock, 30)  # prepare has run
    assert runner.kinds() == ["prepare"]
    store.close()
    # the computer restarts: a new daemon on the same store, the same calendar
    d2, _, runner2, _, _ = build(settings, [ev("a", 70)], store=JobStore(db), clock=clock)
    await d2.start()
    await run_for(d2, clock, 50)
    assert runner2.kinds() == ["warm", "attend", "cool"]  # prepare is not repeated


async def test_daemon_start_joins_a_meeting_under_way_for_under_ten_minutes_at_once(settings):
    d, cal, runner, store, clock = build(settings, [ev("a", -8)])
    await d.start()
    await run_for(d, clock, 2)
    assert runner.kinds()[:2] == ["prepare", "attend"] or "attend" in runner.kinds()
    assert "prepare" in runner.kinds()  # the update is prepared on the spot
    attend_at = next(t for k, _, t in runner.calls if k == "attend")
    assert attend_at - BASE <= 60


async def test_a_meeting_under_way_for_over_ten_minutes_is_not_joined_and_you_are_told(settings):
    mail = Mail()
    d, cal, runner, store, clock = build(settings, [ev("a", -12)], mail=mail)
    await d.start()
    await run_for(d, clock, 2)
    assert "attend" not in runner.kinds()
    assert store.get_meeting("cal-a").skip_kind == SKIP_MISSED
    await d.sync()
    assert mail.sent == [("Meeting a", SKIPPED, SKIP_MISSED)]


async def test_of_two_overlapping_meetings_the_first_is_attended_the_other_skipped_with_a_notice(settings):
    mail = Mail()
    d, cal, runner, store, clock = build(settings, [ev("b", 70, title="B"), ev("a", 65, title="A")], mail=mail)
    await d.start()
    await run_for(d, clock, 80)
    assert [c[1] for c in runner.calls if c[0] == "attend"] == ["A"]
    assert mail.sent == [("B", SKIPPED, "conflict")]


async def test_zoom_invite_is_skipped_with_an_email(settings):
    mail = Mail()
    d, cal, runner, store, clock = build(settings, [ev("z", 70, meet="", location="https://acme.zoom.us/j/12345678")], mail=mail)
    await d.start()
    await run_for(d, clock, 80)
    assert runner.calls == [] and mail.sent == [("Meeting z", SKIPPED, "not_meet")]


async def test_cancelled_meeting_is_dropped_and_moved_one_follows(settings):
    d, cal, runner, store, clock = build(settings, [ev("a", 70, title="A"), ev("b", 70 + 60, title="B")])
    await d.start()
    await run_for(d, clock, 5)
    cal.cancel("a")
    cal.put(ev("b", 70 + 90, title="B"))
    await run_for(d, clock, 200)
    assert [c[1] for c in runner.calls if c[0] == "attend"] == ["B"]
    at = next(t for k, _, t in runner.calls if k == "attend")
    assert at == pytest.approx(BASE + 160 * M, abs=30)  # the new time


async def test_calendar_polled_every_five_minutes_and_a_failing_poll_is_survived(settings):
    d, cal, runner, store, clock = build(settings, [ev("a", 70)])
    await d.start()
    n = cal.listed
    cal.fail = True
    await run_for(d, clock, 11)
    assert cal.listed == n + 2  # polls at +5 and +10 minutes, both failing
    cal.fail = False
    await run_for(d, clock, 70)
    assert "attend" in runner.kinds()  # the schedule never depended on the poll


async def test_a_failed_join_is_reported_and_the_gpu_still_cooled(settings):
    mail = Mail()
    clock = FakeClock()
    runner = FakeRunner(clock, fail=("attend",))
    d, cal, runner, store, clock = build(settings, [ev("a", 70)], runner=runner, mail=mail, clock=clock)
    await d.start()
    await run_for(d, clock, 80)
    assert store.get_meeting("cal-a").state == FAILED
    assert runner.kinds()[-1] == "cool"
    assert mail.sent == [("Meeting a", FAILED, "")]


async def test_gpu_stays_warm_between_back_to_back_meetings(settings):
    clock = FakeClock()
    runner = FakeRunner(clock, hold=True)
    d, cal, runner, store, clock = build(settings, [ev("a", 5, 10, title="A"), ev("b", 15, 10, title="B")], runner=runner, clock=clock)
    await d.start()
    await run_for(d, clock, 6)
    runner.release.set()
    await run_for(d, clock, 1)
    assert "cool" not in runner.kinds()  # B starts within warm-lead + 10 minutes
    runner.release = asyncio.Event()
    await run_for(d, clock, 30)
    runner.release.set()
    await run_for(d, clock, 2)
    assert runner.kinds().count("attend") == 2 and runner.kinds()[-1] == "cool"


async def test_skipping_the_meeting_in_progress_makes_saras_leave(settings):
    clock = FakeClock()
    runner = FakeRunner(clock, hold=True)
    d, cal, runner, store, clock = build(settings, [ev("a", 5)], runner=runner, clock=clock)
    await d.start()
    await run_for(d, clock, 6)
    assert store.get_meeting("cal-a").state == RUNNING
    from saras.auto.commands import skip_meeting
    skip_meeting(store, "cal-a", clock.now())
    await run_for(d, clock, 1)
    assert runner.stopped == 1
    await run_for(d, clock, 1)
    assert store.get_meeting("cal-a").state == SKIPPED  # not overwritten with done


async def test_without_a_calendar_manual_meetings_still_run(settings):
    from saras.auto.commands import schedule_meeting
    from datetime import datetime, timezone

    d, _, runner, store, clock = build(settings, api=False)
    m = schedule_meeting(settings, store, "https://meet.google.com/abc-defg-hij", "11:00", datetime.fromtimestamp(BASE, timezone.utc))
    await d.start()
    await run_for(d, clock, int((m.start - BASE) / M) + 2)
    assert runner.kinds() == ["prepare", "warm", "attend", "cool"]
