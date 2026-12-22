import subprocess

from saras.auto.model import DONE, SKIP_MISSED, SKIPPED
from saras.auto.model import Meeting
from saras.local import checks
from saras.local.awake import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, KeepAwake, inhibit_command, meeting_due, tool_available
from tests.fakes_auto import BASE
from tests.test_auto_daemon import FakeRunner, M, Mail, build, ev, run_for


class FakeProc:
    def __init__(self, cmd):
        self.cmd, self.terminated = cmd, False

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


class Spawner:
    def __init__(self):
        self.procs = []

    def __call__(self, cmd, **kw):
        self.procs.append(FakeProc(cmd))
        return self.procs[-1]


def test_linux_uses_systemd_inhibit_and_releases():
    sp = Spawner()
    k = KeepAwake("linux", spawn=sp)
    assert k.hold() and k.hold() and len(sp.procs) == 1
    assert sp.procs[0].cmd[0] == "systemd-inhibit" and "sleep" in sp.procs[0].cmd[1]
    k.release()
    k.release()
    assert sp.procs[0].terminated and not k.held


def test_mac_uses_caffeinate():
    sp = Spawner()
    k = KeepAwake("mac", spawn=sp)
    k.hold()
    assert sp.procs[0].cmd[0] == "caffeinate"


def test_windows_sets_and_clears_execution_state():
    calls = []
    k = KeepAwake("windows", win_set=lambda f: calls.append(f) or 1)
    k.hold()
    k.release()
    assert calls == [ES_CONTINUOUS | ES_SYSTEM_REQUIRED, ES_CONTINUOUS]


def test_missing_tool_is_survivable():
    def boom(*a, **k):
        raise FileNotFoundError

    k = KeepAwake("linux", spawn=boom)
    assert k.hold() is False and not k.held


def test_tool_availability():
    assert tool_available("windows", lambda c: None)
    assert not tool_available("linux", lambda c: None)
    assert tool_available("mac", lambda c: "/usr/bin/caffeinate")
    assert inhibit_command("windows") is None


def test_meeting_due_window():
    def m(state, start, end):
        return Meeting("x", "t", "u", start, end, state=state)

    now = 1000.0
    assert meeting_due([m("scheduled", now + 599, now + 3000)], now)
    assert not meeting_due([m("scheduled", now + 601, now + 3000)], now)
    assert meeting_due([m("running", now - 5000, now - 4000)], now)
    assert not meeting_due([m("scheduled", now - 5000, now - 4000)], now)
    assert not meeting_due([m("done", now, now + 10)], now)


class Recorder(KeepAwake):
    def __init__(self):
        super().__init__("linux", spawn=lambda *a, **k: FakeProc(a))
        self.log = []

    def hold(self):
        if not self.held:
            self.log.append("hold")
        return super().hold()

    def release(self):
        if self.held:
            self.log.append("release")
        super().release()


async def test_daemon_holds_awake_from_ten_minutes_before_until_the_meeting_ends(settings):
    d, cal, runner, store, clock = build(settings, [ev("a", 40, minutes=30)])
    d.awake = Recorder()
    await d.start()
    await run_for(d, clock, 20)  # 20 minutes before the start: free to sleep
    assert d.awake.log == []
    await run_for(d, clock, 15)  # now 5 minutes before
    assert d.awake.log == ["hold"] and d.awake.held
    await run_for(d, clock, 40)  # meeting over (FakeRunner attends instantly)
    assert d.awake.log == ["hold", "release"] and not d.awake.held


async def test_daemon_holds_while_attending_and_releases_on_shutdown(settings):
    clock_runner = None
    d, cal, runner, store, clock = build(settings, [ev("a", 1, minutes=30)], runner=None)
    runner.hold = True
    d.awake = Recorder()
    await d.start()
    await run_for(d, clock, 3)
    assert d.current is not None and d.awake.held
    await d.shutdown()
    assert not d.awake.held
    _ = clock_runner


async def test_daemon_writes_a_heartbeat_doctor_reads(settings):
    d, cal, runner, store, clock = build(settings, [])
    await d.start()
    await run_for(d, clock, 2)
    assert abs(checks.read_heartbeat(settings) - clock.now()) < 60


async def test_meeting_missed_while_the_computer_was_off_gets_an_email(settings):
    # the daemon ran until BASE, the computer was off for 3 hours, and a meeting took place meanwhile
    checks.write_heartbeat(settings, BASE)
    mail = Mail()
    d, cal, runner, store, clock = build(settings, [ev("a", 60, minutes=30, title="Standup")], mail=mail)
    clock.advance(3 * 3600)
    await d.start()
    m = store.get_meeting("cal-a")
    assert m.state == SKIPPED and m.skip_kind == SKIP_MISSED
    assert mail.sent == [("Standup", SKIPPED, SKIP_MISSED)]
    await d.step()
    assert len(mail.sent) == 1  # once only
    assert "attend" not in runner.kinds()


async def test_known_meeting_missed_is_emailed_at_once(settings):
    mail = Mail()
    d, cal, runner, store, clock = build(settings, [ev("a", 30, minutes=60, title="Review")], mail=mail)
    await d.start()
    checks.write_heartbeat(settings, clock.now())
    d.next_sync = float("inf")  # no calendar poll in between: the notice must not wait for one
    clock.advance(45 * M)  # the computer slept through the start by 10+ minutes
    for _ in range(3):  # prepare and warm are due too; join follows them
        await d.step()
        await d.scheduler.idle()
    assert store.get_meeting("cal-a").skip_kind == SKIP_MISSED
    assert mail.sent == [("Review", SKIPPED, SKIP_MISSED)]


async def test_a_clean_start_does_not_invent_missed_meetings(settings):
    mail = Mail()
    d, cal, runner, store, clock = build(settings, [ev("old", -50, minutes=30)], mail=mail)
    await d.start()  # first ever run: no heartbeat
    assert store.get_meeting("cal-old") is None and mail.sent == []


async def test_notice_text_for_a_missed_meeting(settings):
    from saras.auto.notices import notice_text

    m = Meeting("x", "Standup", "https://meet.google.com/a", BASE, BASE + 60, state=SKIPPED, skip_kind=SKIP_MISSED, reason="r")
    subject, body = notice_text(settings, m)
    assert "missed" in subject and "off or asleep" in body
    _ = (DONE, FakeRunner, subprocess)
