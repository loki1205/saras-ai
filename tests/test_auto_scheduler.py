from saras.auto.model import JOB_DONE, JOB_FAILED, JOIN, PREPARE, SCHEDULED, SKIPPED, WARM, Meeting, job_times
from saras.auto.scheduler import Scheduler
from saras.auto.store import JobStore
from tests.fakes_auto import BASE, FakeClock

START = BASE + 2 * 3600


def setup(late=10, fail=()):
    store, clock, calls = JobStore(":memory:"), FakeClock(), []

    def handler(kind):
        async def h(m):
            calls.append((kind, m.id, clock.now()))
            if kind in fail:
                raise RuntimeError("boom")
        return h

    missed = []

    async def on_missed(m):
        missed.append(m.id)

    sched = Scheduler(store, clock, {k: handler(k) for k in (PREPARE, WARM, JOIN)}, late, on_missed)
    return store, clock, sched, calls, missed


def add(store, mid="m1", start=START, end=None):
    store.put_meeting(Meeting(mid, "Standup", "https://meet.google.com/abc-defg-hij", start, end or start + 1800))
    store.replace_jobs(mid, job_times(start, 60, 3))


async def run_to(clock, sched, t, step=30):
    while clock.now() < t:
        clock.advance(min(step, t - clock.now()))
        await sched.tick()
        await sched.idle()


async def test_prepare_warm_join_run_at_their_times():
    store, clock, sched, calls, _ = setup()
    add(store)
    await run_to(clock, sched, START + 60)
    assert [(k, t) for k, _, t in calls] == [(PREPARE, START - 3600), (WARM, START - 180), (JOIN, START)]
    assert all(j.state == JOB_DONE for j in store.jobs_of("m1"))


async def test_failed_prepare_does_not_stop_the_join():
    store, clock, sched, calls, _ = setup(fail=(PREPARE, WARM))
    add(store)
    await run_to(clock, sched, START + 60)
    assert [k for k, _, _ in calls] == [PREPARE, WARM, JOIN]
    assert [j.state for j in store.jobs_of("m1")] == [JOB_FAILED, JOB_FAILED, JOB_DONE]


async def test_restart_keeps_the_schedule(tmp_path):
    db = tmp_path / "s.db"
    store = JobStore(db)
    add(store)
    store.close()
    _, clock, old, calls, _ = setup()
    sched = Scheduler(JobStore(db), clock, old.handlers, 10)
    sched.recover()
    await run_to(clock, sched, START + 60)
    assert [k for k, _, _ in calls] == [PREPARE, WARM, JOIN]


async def test_overdue_jobs_run_in_order():
    store, clock, sched, calls, _ = setup()
    add(store, start=BASE + 60)  # prepare and warm are overdue already
    for _ in range(3):
        await sched.tick()
        await sched.idle()
    assert [k for k, _, _ in calls] == [PREPARE, WARM]  # join is not due yet
    await run_to(clock, sched, BASE + 120)
    assert [k for k, _, _ in calls] == [PREPARE, WARM, JOIN]


async def test_meeting_under_way_under_ten_minutes_is_joined_at_once():
    store, clock, sched, calls, missed = setup()
    add(store, start=BASE - 9 * 60, end=BASE + 1800)
    for _ in range(4):
        await sched.tick()
        await sched.idle()
    assert [k for k, _, _ in calls] == [PREPARE, WARM, JOIN]
    assert not missed


async def test_meeting_under_way_over_ten_minutes_is_not_joined():
    store, clock, sched, calls, missed = setup()
    add(store, start=BASE - 11 * 60, end=BASE + 1800)
    for _ in range(4):
        await sched.tick()
        await sched.idle()
    assert JOIN not in [k for k, _, _ in calls]
    assert missed == ["m1"]
    assert store.get_meeting("m1").state == SKIPPED


async def test_interrupted_job_restarts_after_recover():
    store, clock, sched, calls, _ = setup()
    add(store)
    store.set_job(store.jobs_of("m1")[2].id, "running")
    store.set_state("m1", "running")
    sched.recover()
    assert store.get_meeting("m1").state == SCHEDULED
    assert store.jobs_of("m1")[2].state == "pending"


async def test_jobs_of_an_inactive_meeting_are_dropped():
    store, clock, sched, calls, _ = setup()
    add(store)
    store.set_state("m1", "cancelled")
    await run_to(clock, sched, START + 60)
    assert calls == []
