import dataclasses

import pytest

from tests.fake_attendee import API_KEY, FakeAttendee
from saras.attendee_client import AttendeeClient
from saras.audio_server import RealtimeAudioServer
from saras.meet import GoogleMeetAdapter
from saras.settings import Owner, Settings

MEET = "https://meet.google.com/abc-defg-hij"


@pytest.fixture
def owner():
    return Owner(name="Ada Example", email="ada@example.com", time_zone="Europe/Oslo", display_names=("Ada", "Ada E"))


@pytest.fixture
def settings(owner, tmp_path):
    return Settings(
        owner=owner,
        attendee_api_key=API_KEY,
        realtime_host="127.0.0.1",
        realtime_port=0,
        realtime_public_url="ws://127.0.0.1:0",
        poll_interval_seconds=0.02,
        alone_grace_seconds=0.2,
        join_timeout_seconds=5,
        state_dir=tmp_path / "state",
        recordings_dir=tmp_path / "rec",
        quick_answers=False,  # most tests exercise the brain; quick answers have their own tests (test_quick.py)
    )


@pytest.fixture
async def fake():
    f = FakeAttendee()
    await f.start()
    yield f
    await f.stop()


@pytest.fixture
async def make_adapter(settings, fake):
    """Build an adapter wired to the fake; its audio server is started so the public URL is right."""
    made = []

    async def make(**overrides):
        s = dataclasses.replace(settings, attendee_base_url=fake.url, **overrides)
        audio = RealtimeAudioServer("127.0.0.1", 0)
        port = await audio.start()
        s = dataclasses.replace(s, realtime_public_url=f"ws://127.0.0.1:{port}")
        client = AttendeeClient(fake.url, API_KEY)
        a = GoogleMeetAdapter(s, client, audio)
        made.append(a)
        return a

    yield make
    for a in made:
        await a.leave()
        await a.client.close()


# A stuck async test fails with a traceback after 30 s instead of hanging the run.
# (pytest-timeout's 60 s limit stays as the last resort; on Windows it kills the whole process.)
import asyncio as _asyncio
import functools as _functools
import inspect as _inspect

ASYNC_TEST_LIMIT_SECONDS = 30


def pytest_collection_modifyitems(items):
    for item in items:
        fn = getattr(item, "obj", None)
        if fn is None or not _inspect.iscoroutinefunction(fn) or getattr(fn, "_saras_limited", False):
            continue

        def limit(fn):
            @_functools.wraps(fn)
            async def limited(*args, **kwargs):
                return await _asyncio.wait_for(fn(*args, **kwargs), getattr(fn, "async_limit", ASYNC_TEST_LIMIT_SECONDS))
            limited._saras_limited = True
            return limited

        item.obj = limit(fn)
