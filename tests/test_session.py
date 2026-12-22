import asyncio

import pytest

from saras.session import CallSession
from saras.types import JoinMode
from tests.conftest import MEET


async def make_session(make_adapter, **kw):
    a = await make_adapter(**kw)
    s = CallSession(a, a.settings)
    return a, s


async def test_announcement_posted_on_join(fake, make_adapter):
    a, s = await make_session(make_adapter)
    await s.start(MEET, JoinMode.SIGNED_IN)
    await s.wait_joined(5)
    await asyncio.sleep(0.1)
    assert fake.last_bot.chats == [
        "Hi, I'm Saras, Ada Example's AI assistant. I'm taking notes for them and may answer questions about their work."
    ]
    await s.close()


async def test_leaves_when_meeting_ends(fake, make_adapter):
    a, s = await make_session(make_adapter)
    await s.start(MEET)
    await s.wait_joined(5)
    fake.end_meeting()
    assert await asyncio.wait_for(s.wait_closed(), 5) == "meeting ended"


async def test_leaves_when_alone(fake, make_adapter):
    a, s = await make_session(make_adapter)
    await s.start(MEET)
    await s.wait_joined(5)
    await asyncio.sleep(0.1)
    fake.participant("Bob")
    await asyncio.sleep(0.2)
    assert not s.closed.is_set()  # not alone while Bob is there
    fake.participant("Bob", "leave")
    assert await asyncio.wait_for(s.wait_closed(), 5) == "everyone else left"
    assert fake.last_bot.left  # a real leave request was sent


async def test_alone_grace_is_cancelled_if_someone_returns(fake, make_adapter):
    a, s = await make_session(make_adapter, alone_grace_seconds=0.6)
    await s.start(MEET)
    await s.wait_joined(5)
    fake.participant("Bob")
    await asyncio.sleep(0.2)
    fake.participant("Bob", "leave")
    await asyncio.sleep(0.3)
    fake.participant("Cy")
    await asyncio.sleep(0.8)
    assert not s.closed.is_set()
    await s.close()


async def test_does_not_leave_an_empty_meeting_it_just_joined(fake, make_adapter):
    a, s = await make_session(make_adapter)
    await s.start(MEET)
    await s.wait_joined(5)
    await asyncio.sleep(0.6)  # longer than the grace period, but nobody ever came
    assert not s.closed.is_set()
    await s.close()


async def test_leaves_on_request(fake, make_adapter):
    a, s = await make_session(make_adapter)
    await s.start(MEET)
    await s.wait_joined(5)
    await s.close("saras leave")
    assert s.end_reason == "saras leave" and fake.last_bot.left


async def test_leaves_at_time_limit(fake, make_adapter):
    a, s = await make_session(make_adapter, max_meeting_minutes=0.01)  # 0.6 s
    await s.start(MEET)
    await s.wait_joined(5)
    assert "time limit" in await asyncio.wait_for(s.wait_closed(), 5)
    assert fake.last_bot.left


async def test_failed_join_closes_with_reason(fake, make_adapter):
    a, s = await make_session(make_adapter)
    await s.start(MEET, JoinMode.GUEST)
    fake.last_bot.state = "fatal_error"
    fake.last_bot.events.append({"type": "could_not_join", "sub_type": "meeting_not_found"})
    with pytest.raises(RuntimeError, match="did not join"):
        await s.wait_joined(5)
    assert s.failure.endswith("meeting_not_found")


async def test_waiting_room_timeout(fake, make_adapter):
    a, s = await make_session(make_adapter, join_timeout_seconds=0.3)
    await s.start(MEET, JoinMode.GUEST)
    with pytest.raises(RuntimeError):
        await s.wait_joined(5)
    assert "timed out" in s.failure
