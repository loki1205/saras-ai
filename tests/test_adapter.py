import asyncio

from saras.types import JoinMode, Status
from tests.conftest import MEET

import pytest


async def collect(stream, n, timeout=5):
    out = []
    async def go():
        async for x in stream:
            out.append(x)
            if len(out) >= n:
                return
    await asyncio.wait_for(go(), timeout)
    return out


async def join_and_wait(adapter, fake, mode=JoinMode.SIGNED_IN, admit=False):
    statuses = adapter.status_events()
    await adapter.join(MEET, mode)
    seen = []
    async for ev in statuses:
        seen.append(ev)
        if ev.status is Status.WAITING_TO_BE_ADMITTED and admit:
            fake.admit()
        if ev.status in (Status.JOINED, Status.FAILED, Status.ENDED):
            break
    return seen


async def test_signed_in_join_needs_no_admit(fake, make_adapter):
    a = await make_adapter()
    seen = await join_and_wait(a, fake)
    assert [e.status for e in seen] == [Status.JOINING, Status.JOINED]
    assert fake.last_bot.use_login
    assert fake.last_bot.payload["bot_name"] == "Saras (Ada Example's AI assistant)"
    assert fake.last_bot.payload["websocket_settings"]["audio"]["sample_rate"] == 16000


async def test_guest_waits_then_is_admitted(fake, make_adapter):
    a = await make_adapter()
    seen = await join_and_wait(a, fake, JoinMode.GUEST, admit=True)
    assert [e.status for e in seen] == [
        Status.JOINING, Status.WAITING_TO_BE_ADMITTED, Status.ADMITTED, Status.JOINED]
    assert not fake.last_bot.use_login


async def test_refused_signed_in_falls_back_to_guest(fake, make_adapter, caplog):
    fake.signed_in = "refused"
    fake.guest_auto_admit = True
    caplog.set_level("INFO", logger="saras")
    a = await make_adapter()
    seen = await join_and_wait(a, fake)
    assert seen[-1].status is Status.JOINED
    assert len(fake.bots) == 2
    assert [b.use_login for b in fake.bots.values()] == [True, False]
    assert a.mode is JoinMode.GUEST
    assert any("login_attempt_failed" in e.reason and "falling back to guest" in e.reason for e in seen)
    assert "falling back to guest" in caplog.text and "login_attempt_failed" in caplog.text


async def test_fallback_guest_still_waits_for_admit(fake, make_adapter):
    fake.signed_in = "refused"
    a = await make_adapter()
    seen = await join_and_wait(a, fake, admit=True)
    assert Status.WAITING_TO_BE_ADMITTED in [e.status for e in seen]
    assert seen[-1].status is Status.JOINED


async def test_guest_failure_is_reported(fake, make_adapter):
    a = await make_adapter()
    statuses = a.status_events()
    await a.join(MEET, JoinMode.GUEST)
    fake.last_bot.state = "fatal_error"
    fake.last_bot.events.append({"type": "could_not_join", "sub_type": "meeting_not_found"})
    last = None
    async for ev in statuses:
        last = ev
        if ev.status is Status.FAILED:
            break
    assert "meeting_not_found" in last.reason


async def test_rejects_non_meet_links(make_adapter):
    a = await make_adapter()
    with pytest.raises(ValueError, match="Google Meet"):
        await a.join("https://zoom.us/j/123", JoinMode.GUEST)


async def test_api_key_sent_but_never_logged(fake, make_adapter, caplog):
    caplog.set_level("DEBUG")
    a = await make_adapter()
    await join_and_wait(a, fake)
    assert set(fake.auth_headers) == {"Token test-key-123"}
    assert "test-key-123" not in caplog.text


async def test_captions_with_speakers_and_timestamps(fake, make_adapter):
    a = await make_adapter()
    caps = a.captions()
    await join_and_wait(a, fake)
    fake.add_caption("Bob", "Hello everyone", 1200, 2000)
    fake.add_caption("Priya", "Morning", 4500, 800)
    got = await collect(caps, 2)
    assert (got[0].speaker, got[0].text, got[0].start, got[0].end) == ("Bob", "Hello everyone", 1.2, 3.2)
    assert got[1].speaker == "Priya" and got[1].start == 4.5
    await asyncio.sleep(0.15)  # polling again must not repeat captions
    fake.add_caption("Bob", "Third", 9000)
    assert (await collect(caps, 1))[0].text == "Third"


async def test_participants_tracked(fake, make_adapter):
    a = await make_adapter()
    events = a.participant_events()
    await join_and_wait(a, fake)
    fake.participant("Bob")
    fake.participant("Bob", "leave")
    got = await collect(events, 3)
    assert [(e.kind, e.participant.name) for e in got][1:] == [("join", "Bob"), ("leave", "Bob")]
    assert got[0].participant.is_self
    assert [p.name for p in a.participants() if not p.is_self] == []
    fake.participant("Cy")
    await collect(events, 1)
    assert [p.name for p in a.participants() if not p.is_self] == ["Cy"]


async def test_mixed_audio_frames(fake, make_adapter):
    a = await make_adapter()
    frames = a.audio_frames()
    await join_and_wait(a, fake)
    got = await collect(frames, 5)
    assert all(f.sample_rate == 16000 and len(f.pcm) == 3200 for f in got)
    ts = [f.timestamp_ms for f in got]
    assert ts == sorted(ts) and ts[1] - ts[0] == 100


async def test_speech_events_are_not_presence_changes(fake, make_adapter):
    a = await make_adapter()
    await join_and_wait(a, fake)
    fake.participant("Bob")
    fake.participant("Bob", "speech_start")
    await asyncio.sleep(0.2)
    assert [p.name for p in a.participants() if not p.is_self] == ["Bob"]


async def test_participant_events_follow_pagination(fake, make_adapter):
    a = await make_adapter()
    await join_and_wait(a, fake)
    page2 = [{"id": "z", "participant_name": "Zed", "participant_uuid": "u-z", "event_type": "join", "timestamp_ms": 5}]
    fake.page2 = page2
    fake.participant("Bob")
    await asyncio.sleep(0.3)
    assert {p.name for p in a.participants() if not p.is_self} == {"Bob", "Zed"}
