import asyncio
import io
import time
import wave

import aiohttp

from tests.fake_attendee import sine_pcm
from saras.audio_server import RealtimeAudioServer
from saras.wav import beep, read_wav_16k_mono, write_wav

from tests.test_adapter import join_and_wait
from tests.conftest import MEET


def test_wav_resample_and_mono(tmp_path):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(sine_pcm(500, rate=48000) * 2)  # not truly stereo-interleaved, only size matters
    buf.seek(0)
    pcm = read_wav_16k_mono(buf)
    assert abs(len(pcm) / 32000 - 0.5) < 0.05  # 0.5 s at 16 kHz mono 16-bit


def test_write_and_read_roundtrip(tmp_path):
    p = tmp_path / "x.wav"
    write_wav(p, beep(0.5))
    import numpy as np

    back = np.frombuffer(read_wav_16k_mono(p), "<i2").astype(int)
    orig = np.frombuffer(beep(0.5), "<i2").astype(int)
    assert len(back) == len(orig) and np.abs(back - orig).max() <= 2


async def test_incoming_frames_decoded_with_timestamps():
    srv = RealtimeAudioServer("127.0.0.1", 0, token="t")
    port = await srv.start()
    frames = srv.audio_frames()
    import base64, json

    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"ws://127.0.0.1:{port}/audio/t") as ws:
            for ts in (0, 100):
                await ws.send_str(json.dumps({"trigger": "realtime_audio.mixed", "data": {
                    "chunk": base64.b64encode(sine_pcm(100)).decode(), "timestamp_ms": ts}}))
            await ws.send_str("garbage")  # ignored
            a, b = await asyncio.wait_for(frames.__anext__(), 2), await asyncio.wait_for(frames.__anext__(), 2)
    assert (a.timestamp_ms, b.timestamp_ms) == (0, 100)
    assert a.sample_rate == 16000 and a.duration_ms == 100
    await srv.stop()


async def test_wrong_token_rejected():
    srv = RealtimeAudioServer("127.0.0.1", 0, token="right")
    port = await srv.start()
    async with aiohttp.ClientSession() as http:
        try:
            await http.ws_connect(f"ws://127.0.0.1:{port}/audio/wrong")
            assert False, "should have been rejected"
        except aiohttp.WSServerHandshakeError as e:
            assert e.status == 403
    await srv.stop()


async def test_speak_is_paced_at_real_time_without_gaps(fake, make_adapter):
    a = await make_adapter()
    await join_and_wait(a, fake)
    pcm = sine_pcm(1500)
    t0 = time.monotonic()
    h = await a.speak(pcm)
    await h.wait()
    elapsed = time.monotonic() - t0
    await asyncio.sleep(0.1)  # let the fake read the last chunk
    assert 1.2 < elapsed < 1.9  # not blasted out instantly, not slower than real time
    assert fake.output_pcm() == pcm
    # never more than ~200 ms queued ahead of real time: playback finished right about now
    assert fake.playback_remaining() <= 0.35
    # gaps: each chunk arrived before the previous one finished playing
    times = [t for t, _ in fake.output_chunks]
    assert max(b - a_ for a_, b in zip(times, times[1:])) < 0.2


async def test_stop_silences_within_200ms(fake, make_adapter):
    a = await make_adapter()
    await join_and_wait(a, fake)
    h = await a.speak(sine_pcm(5000))
    await asyncio.sleep(0.8)
    assert fake.playback_remaining() > 0  # still talking
    h.stop()
    stopped_at = time.monotonic()
    await h.wait()
    assert h.stopped
    await asyncio.sleep(0.4)
    silence_after = fake.playhead - stopped_at
    assert silence_after <= 0.25, silence_after
    sent = len(fake.output_pcm())
    await asyncio.sleep(0.3)
    assert len(fake.output_pcm()) == sent  # nothing more is sent


async def test_speak_accepts_async_stream(fake, make_adapter):
    a = await make_adapter()
    await join_and_wait(a, fake)

    async def gen():
        for _ in range(3):
            yield sine_pcm(100)
            await asyncio.sleep(0.01)

    h = await a.speak(gen())
    await h.wait()
    await asyncio.sleep(0.1)
    assert len(fake.output_pcm()) == 3 * 3200


async def test_audio_survives_attendee_reconnect(fake, make_adapter):
    a = await make_adapter()
    frames = a.audio_frames()
    await join_and_wait(a, fake)
    await asyncio.wait_for(frames.__anext__(), 2)
    n = a.audio.connections
    fake.drop_audio_connection()
    for _ in range(100):
        if a.audio.connections > n:
            break
        await asyncio.sleep(0.05)
    assert a.audio.connections > n
    assert (await asyncio.wait_for(frames.__anext__(), 2)).sample_rate == 16000
    h = await a.speak(sine_pcm(300))
    await h.wait()
    await asyncio.sleep(0.1)
    assert len(fake.output_pcm()) == 3 * 3200
