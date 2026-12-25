import asyncio
import json
import time
import wave

import numpy as np
import pytest
from aiohttp import web

from saras.cli import main
from saras.settings import ConfigError, load_settings
from saras.speech import gpu
from saras.speech.budget import BudgetExceeded, UsageLog
from saras.speech.client import ModalSpeechService, SpeechError
from saras.speech.fake import FakeSpeechService
from saras.speech.protocol import check_secret, serve
from saras.speech.voice import VoiceSampleError, VoiceStore, check_sample, load_sample, set_voice

H = 3600


# ---- budget guard ---------------------------------------------------------------------------
def make_log(tmp_path, **kw):
    return UsageLog(tmp_path / "u.jsonl", idle_seconds=300, hourly_usd=1.0, limit_usd=kw.get("limit", 25.0))


NOW = 1_800_000_000.0  # 2027-01-15


def test_usage_sums_sessions_with_explicit_end(tmp_path):
    u = make_log(tmp_path)
    u.start(NOW); u.end(NOW + 2 * H)
    u.start(NOW + 5 * H); u.end(NOW + 6 * H)
    m = u.month_usage(NOW + 10 * H)
    assert m.sessions == 2 and m.hours == pytest.approx(3) and m.estimated_usd == 3.0


def test_session_without_end_scales_down_after_idle(tmp_path):
    u = make_log(tmp_path)
    u.start(NOW); u.activity(NOW + H)
    # long after: it ended 300 s after the last request
    assert u.month_usage(NOW + 20 * H).hours == pytest.approx(1 + 300 / H)
    # right now: still running, counted up to now
    assert u.month_usage(NOW + H + 100).hours == pytest.approx(1 + 100 / H)


def test_new_start_closes_previous_session(tmp_path):
    u = make_log(tmp_path)
    u.start(NOW)  # never used, never ended
    u.start(NOW + 10 * H); u.end(NOW + 11 * H)
    assert u.month_usage(NOW + 12 * H).hours == pytest.approx(300 / H + 1)


def test_only_this_month_counts(tmp_path):
    u = make_log(tmp_path)
    u.start(NOW - 40 * 86400); u.end(NOW - 40 * 86400 + 5 * H)
    assert u.month_usage(NOW).estimated_usd == 0


def test_torn_line_is_ignored(tmp_path):
    u = make_log(tmp_path)
    u.start(NOW); u.end(NOW + H)
    with u.path.open("a") as f:
        f.write('{"event": "sta')
    assert u.month_usage(NOW + 2 * H).hours == pytest.approx(1)


def test_check_refuses_at_limit(tmp_path):
    u = make_log(tmp_path, limit=2.0)
    u.start(NOW); u.end(NOW + 2 * H)
    with pytest.raises(BudgetExceeded):
        u.check(NOW + 3 * H)
    make_log(tmp_path, limit=2.01).check(NOW + 3 * H)  # just under: fine


# ---- websocket protocol and client ----------------------------------------------------------
SECRET = "s3cret-value"


@pytest.fixture
async def server():
    svc = FakeSpeechService(["namaste duniya"], language="hi", sentence_delay=0.05)
    activity = []

    async def ws_handler(request):
        if not check_secret(request.headers.get("X-Saras-Secret") or request.headers.get("Authorization"), SECRET):
            return web.Response(status=403)
        ws = web.WebSocketResponse()
        await ws.prepare(request)

        async def receive():
            msg = await ws.receive()
            return msg.data if msg.type == web.WSMsgType.TEXT else None

        await serve(receive, ws.send_str, svc, on_activity=lambda: activity.append(1))
        return ws

    app = web.Application()
    app.router.add_get("/ws", ws_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    yield f"ws://127.0.0.1:{port}/ws", svc, activity
    await runner.cleanup()


async def test_transcribe_returns_text_and_language(server):
    url, svc, activity = server
    c = ModalSpeechService(url, SECRET)
    t = await c.transcribe(b"\x01\x00" * 1600)
    assert (t.text, t.language) == ("namaste duniya", "hi")
    assert svc.transcribed == [b"\x01\x00" * 1600] and activity
    await c.close()


async def test_speech_streams_first_sentence_before_the_rest_is_made(server):
    url, svc, _ = server
    c = ModalSpeechService(url, SECRET)
    stream = c.speak("One. Two. Three. Four.")
    first = await anext(stream)
    assert first and svc.sentences_made < 4  # playback could start already
    rest = [x async for x in stream]
    assert len(rest) == 3 and svc.sentences_made == 4
    await c.close()


async def test_stopping_early_cancels_generation(server):
    url, svc, _ = server
    svc.sentence_delay = 0.2
    c = ModalSpeechService(url, SECRET)
    stream = c.speak("One. Two. Three. Four. Five.")
    await anext(stream)
    await stream.aclose()
    await asyncio.sleep(0.6)
    assert svc.sentences_made < 5
    await c.close()


async def test_wrong_secret_is_rejected(server):
    url, *_ = server
    c = ModalSpeechService(url, "wrong")
    with pytest.raises(SpeechError, match="rejected"):
        await c.transcribe(b"\0\0")
    await c.close()


def test_client_needs_url_and_secret():
    with pytest.raises(SpeechError, match="saras warm"):
        ModalSpeechService("", SECRET)
    with pytest.raises(SpeechError, match="SARAS_SPEECH_SECRET"):
        ModalSpeechService("ws://x", "")


async def test_server_reports_service_errors_and_keeps_going():
    class Broken(FakeSpeechService):
        async def transcribe(self, pcm):
            raise ValueError("boom")

    sent, inbox = [], asyncio.Queue()

    async def send(m):
        sent.append(json.loads(m))

    async def receive():
        return await inbox.get()

    task = asyncio.create_task(serve(receive, send, Broken()))
    inbox.put_nowait("not json")
    inbox.put_nowait(json.dumps({"type": "transcribe", "id": 1, "audio": ""}))
    inbox.put_nowait(json.dumps({"type": "speak", "id": 2, "text": "Hi."}))
    await asyncio.sleep(0.1)
    inbox.put_nowait(None)
    await task
    kinds = [(m["type"], m["id"]) for m in sent]
    assert ("error", 0) in kinds and ("error", 1) in kinds and ("done", 2) in kinds


def test_check_secret():
    assert check_secret("abc", "abc")  # the X-Saras-Secret header
    assert not check_secret("", "abc") and not check_secret("abd", "abc")
    assert check_secret("Bearer abc", "abc")
    assert not check_secret("Bearer abd", "abc") and not check_secret(None, "abc")
    assert not check_secret("Bearer ", "") and not check_secret("Bearer ", "abc")


# ---- warm / cool / usage --------------------------------------------------------------------
@pytest.fixture
def gpu_settings(settings):
    import dataclasses
    return dataclasses.replace(settings, speech_secret=SECRET, monthly_limit_usd=1.0, gpu_hourly_usd=1.0)


async def noop_ready(url):
    return None


async def test_warm_deploys_records_session_and_saves_url(gpu_settings):
    calls = []

    def cli(args, env):
        calls.append((args, env))
        return gpu.CliResult(0, "Created web function web => https://ada--saras-speech-speech-web.modal.run\n")

    url = await gpu.warm(gpu_settings, cli, wait_ready=noop_ready)
    assert url == "wss://ada--saras-speech-speech-web.modal.run/ws"
    assert calls[0][0][:2] == ["deploy", "-m"] and calls[0][1]["SARAS_GPU"] == "T4"
    assert gpu.saved_url(gpu_settings) == url
    assert UsageLog.for_settings(gpu_settings).month_usage().sessions == 1


async def test_warm_replaces_an_old_running_version(gpu_settings):
    calls, waits = [], []

    def cli(args, env):
        calls.append(args[:2])
        return gpu.CliResult(0, "Created web function web => https://ada--saras-speech-speech-web.modal.run\n")

    async def ready(url):
        waits.append(url)
        if len(waits) == 1:
            raise gpu.StaleVersion("old")

    await gpu.warm(gpu_settings, cli, wait_ready=ready)
    assert calls == [["deploy", "-m"], ["app", "stop"], ["deploy", "-m"]] and len(waits) == 2


async def test_warm_stops_the_gpu_when_loading_fails(gpu_settings):
    calls = []

    def cli(args, env):
        calls.append(args[:2])
        return gpu.CliResult(0, "https://ada--saras-speech-speech-web.modal.run")

    async def ready(url):
        raise gpu.ModalError("loading the models failed")

    with pytest.raises(gpu.ModalError):
        await gpu.warm(gpu_settings, cli, wait_ready=ready)
    assert calls[-1] == ["app", "stop"]


async def test_warm_refuses_when_month_estimate_reached(gpu_settings):
    u = UsageLog.for_settings(gpu_settings)
    now = time.time()
    u.start(now - 2 * H); u.end(now - H)  # 1 h at $1/h = the $1 limit
    called = []
    with pytest.raises(BudgetExceeded):
        await gpu.warm(gpu_settings, lambda a, e: called.append(a), wait_ready=noop_ready)
    assert called == []  # nothing was started


async def test_warm_needs_secret(settings):
    with pytest.raises(ConfigError):
        await gpu.warm(settings, lambda a, e: gpu.CliResult(0, ""), wait_ready=noop_ready)


async def test_warm_reports_deploy_failure_without_leaking_secret(gpu_settings):
    with pytest.raises(gpu.ModalError) as e:
        await gpu.warm(gpu_settings, lambda a, x: gpu.CliResult(1, f"bad {SECRET}"), wait_ready=noop_ready)
    assert SECRET not in str(e.value)
    assert UsageLog.for_settings(gpu_settings).month_usage().sessions == 0


async def test_cool_stops_app_at_once_and_ends_session(gpu_settings):
    u = UsageLog.for_settings(gpu_settings)
    u.start(time.time() - 600)
    calls = []
    await gpu.cool(gpu_settings, lambda a, e: calls.append(a) or gpu.CliResult(0, ""))
    assert calls == [["app", "stop", "saras-speech", "--yes"]]
    # ended explicitly ~10 minutes in, not "idle 5 minutes after last activity"
    assert 0.15 < u.month_usage().hours < 0.2


def test_usage_command_and_idle_config(gpu_settings):
    assert "GPU session" in gpu.format_usage(gpu_settings)
    assert gpu_settings.gpu_idle_seconds == 300


def test_modal_app_scales_down_after_five_minutes():
    # the app file cannot be imported without Modal; check the configuration it is written with
    from pathlib import Path
    src = (Path(gpu.__file__).parent / "modal_app.py").read_text(encoding="utf-8")
    assert 'SARAS_GPU_IDLE_SECONDS", "300"' in src and "scaledown_window=IDLE" in src and "min_containers=0" in src


# ---- config and CLI -------------------------------------------------------------------------
def test_speech_settings_from_config_and_env(tmp_path):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada"\n[speech]\ngpu = "L4"\nmonthly_limit_usd = 10\nmodal_url = "wss://x/ws"\n', encoding="utf-8")
    s = load_settings(cfg, env={"SARAS_SPEECH_SECRET": "abc", "MODAL_TOKEN_SECRET": "tok"}, env_file=tmp_path / "none")
    assert (s.gpu, s.monthly_limit_usd, s.modal_url, s.speech_secret) == ("L4", 10.0, "wss://x/ws", "abc")
    assert "abc" in s.secrets and "tok" in s.secrets and "abc" not in repr(s)


def test_cli_usage_and_warm_refusal(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada"\n[speech]\nmonthly_limit_usd = 1\ngpu_hourly_usd = 1\n', encoding="utf-8")
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "st"))
    monkeypatch.setenv("SARAS_SPEECH_SECRET", "abc")
    monkeypatch.chdir(tmp_path)
    assert main(["--config", str(cfg), "usage"]) == 0
    assert "$0.00 of $1.00" in capsys.readouterr().out
    u = UsageLog(tmp_path / "st" / "gpu-usage.jsonl", 300, 1.0, 1.0)
    now = time.time()
    u.start(now - 2 * H); u.end(now - H)
    assert main(["--config", str(cfg), "warm"]) == 1
    assert "reached the limit" in capsys.readouterr().err


# ---- voice sample ---------------------------------------------------------------------------
def speech_like(seconds: float, amp: float = 0.3, rate: int = 24000) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return amp * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))


def write(path, samples, rate=24000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return path


class MemStore(VoiceStore):
    def __init__(self):
        self.stored: list[bytes] = []

    def put(self, wav_path):
        self.stored.append(wav_path.read_bytes())
        self.path = wav_path


def test_good_sample_is_converted_and_stored_only_in_the_store(tmp_path):
    f = write(tmp_path / "me.wav", speech_like(15, rate=44100), rate=44100)
    store = MemStore()
    r = set_voice(f, store)
    assert 14.9 < r.seconds < 15.1 and len(store.stored) == 1
    assert not store.path.exists()  # the temporary converted copy is gone
    assert sorted(p.name for p in tmp_path.iterdir()) == ["me.wav"]  # nothing written next to it
    assert store.stored[0][:4] == b"RIFF"


@pytest.mark.parametrize("samples, message", [
    (speech_like(4), "at least 10s"),
    (speech_like(45), "under 30s"),
    (speech_like(15, amp=0.004), "too quiet"),
    (np.clip(speech_like(15, amp=3.0), -1, 1), "clipped"),
])
def test_bad_samples_are_rejected_and_not_stored(tmp_path, samples, message):
    f = write(tmp_path / "me.wav", samples)
    store = MemStore()
    with pytest.raises(VoiceSampleError, match=message):
        set_voice(f, store)
    assert store.stored == []


def test_unreadable_files(tmp_path):
    with pytest.raises(VoiceSampleError):
        load_sample(tmp_path / "missing.wav")
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    with pytest.raises(VoiceSampleError, match="WAV or MP3"):
        load_sample(tmp_path / "notes.txt")


def test_check_sample_accepts_good_audio():
    assert check_sample(speech_like(12)).seconds == pytest.approx(12)


def test_why_refused_never_reveals_the_secret():
    from saras.speech.protocol import why_refused
    assert "no secret header" in why_refused({}, "s3cret")
    assert "does not match" in why_refused({"x-saras-secret": "nope"}, "s3cret")
    assert "no SARAS_SPEECH_SECRET" in why_refused({}, "")
    assert "s3cret" not in why_refused({"x-saras-secret": "nope"}, "s3cret")


# --- GET /health, checked by `saras warm` before the websocket -------------------------------------------------

def _health_settings(tmp_path):
    from types import SimpleNamespace
    return SimpleNamespace(speech_secret="s3cret-value", secrets=["s3cret-value"])


def test_health_url_from_ws_url():
    from saras.speech.gpu import health_url
    assert health_url("wss://me--saras-speech-speech-web.modal.run/ws") == "https://me--saras-speech-speech-web.modal.run/health"


def test_health_check_waits_then_succeeds(tmp_path, monkeypatch):
    import asyncio, json
    from saras.speech import gpu
    real_sleep = asyncio.sleep
    monkeypatch.setattr(gpu.asyncio, "sleep", lambda *_: real_sleep(0))
    answers = [(0, "ClientConnectorError"), (500, "boom"), (200, json.dumps({"ready": True, "version": gpu.expected_version()}))]
    seen = []

    async def get(url, headers):
        seen.append(headers)
        return answers.pop(0)

    asyncio.run(gpu.check_health(_health_settings(tmp_path), "wss://x.modal.run/ws", get=get))
    assert not answers and seen[0] == {"X-Saras-Secret": "s3cret-value"}


def test_health_check_reports_the_load_error_without_the_secret(tmp_path):
    import asyncio, json
    import pytest
    from saras.speech import gpu

    async def get(url, headers):
        return 200, json.dumps({"ready": False, "error": "RuntimeError: Library libcublas.so.12 is not found s3cret-value"})

    with pytest.raises(gpu.ModalError) as e:
        asyncio.run(gpu.check_health(_health_settings(tmp_path), "wss://x.modal.run/ws", get=get))
    assert "libcublas" in str(e.value) and "s3cret-value" not in str(e.value)


def test_health_check_refused_secret(tmp_path):
    import asyncio
    import pytest
    from saras.speech import gpu

    async def get(url, headers):
        return 401, '{"error": "unauthorized"}'

    with pytest.raises(gpu.ModalError, match="secret"):
        asyncio.run(gpu.check_health(_health_settings(tmp_path), "wss://x.modal.run/ws", get=get))


def test_health_check_spots_an_old_version(tmp_path):
    import asyncio
    import pytest
    from saras.speech import gpu

    async def get(url, headers):
        return 404, '{"detail":"Not Found"}'

    with pytest.raises(gpu.StaleVersion):
        asyncio.run(gpu.check_health(_health_settings(tmp_path), "wss://x.modal.run/ws", get=get))


def test_modal_app_route_type_hints_are_real_objects():
    # With postponed annotations FastAPI cannot resolve Request/WebSocket imported inside web(), and treats
    # them as required query parameters: every request then fails with 422 (and the websocket with 500).
    from pathlib import Path
    src = (Path(__file__).parents[1] / "src/saras/speech/modal_app.py").read_text(encoding="utf-8")
    assert "from __future__ import annotations\n" not in src


def test_fastapi_resolves_routes_defined_like_the_modal_app():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    def web():
        from fastapi import FastAPI, Request
        api = FastAPI()

        @api.get("/health")
        def health(request: Request):
            return {"ok": request.url.path}
        return api

    assert TestClient(web()).get("/health").json() == {"ok": "/health"}


def test_health_check_spots_an_old_version_by_its_number(tmp_path):
    import asyncio, json
    from saras.speech import gpu

    async def get(url, headers):
        return 200, json.dumps({"ready": True, "version": "health check, v0"})

    with pytest.raises(gpu.StaleVersion):
        asyncio.run(gpu.check_health(_health_settings(tmp_path), "wss://x.modal.run/ws", get=get))


def test_quick_start_splits_a_long_first_sentence_at_a_comma():
    from saras.speech.sentences import quick_start
    long = "Yesterday, Loknath finished the login fix and reviewed the two open pull requests for the API."
    assert quick_start([long, "Next."]) == [long, "Next."]  # its only comma is too near the start
    s = "Today Loknath is on the API docs, and he is also watching the deploy closely this afternoon."
    assert quick_start([s]) == ["Today Loknath is on the API docs,", "and he is also watching the deploy closely this afternoon."]
    assert quick_start(["Short one."]) == ["Short one."]
    assert quick_start(["No comma anywhere in this fairly long sentence that keeps going on and on."]) == \
        ["No comma anywhere in this fairly long sentence that keeps going on and on."]


# --- language and name hints ---------------------------------------------------------------------------------

def test_choose_language_keeps_whisper_to_the_listed_languages():
    from saras.speech.hints import choose_language
    probs = [("pt", 0.5), ("en", 0.3), ("hi", 0.2)]
    assert choose_language("pt", probs, [], 3.0) is None  # nothing listed: any language
    assert choose_language("pt", probs, ["en"], 3.0) == "en"
    assert choose_language("pt", probs, ["en", "hi"], 3.0) == "en"  # the likeliest listed one
    assert choose_language("hi", probs, ["en", "hi"], 3.0) is None  # its own guess is allowed: keep it
    assert choose_language("ja", probs, ["en", "hi"], 0.6) == "en"  # too short to trust a guess


def test_name_prompt_lists_the_people_once():
    from saras.speech.hints import name_prompt
    assert name_prompt(["Ada Example", "Ada"], ["Divya Kandhasamy", "Saras (Ada's AI assistant)", "ada"]) == \
        "Standup meeting with Ada Example, Ada, Divya Kandhasamy and Saras."


async def test_hints_travel_with_the_transcription_request():
    import asyncio, json
    from saras.speech.protocol import serve
    from saras.speech.types import Transcription

    got = {}

    class Svc:
        async def transcribe(self, pcm, **hints):
            got.update(hints)
            return Transcription("hi", "en")

        async def speak(self, text):
            if False:
                yield b""

    msgs = [json.dumps({"type": "transcribe", "id": 1, "audio": "", "languages": ["en", "hi"], "prompt": "Standup with Ada."})]
    out = []

    async def receive():
        if msgs:
            return msgs.pop()
        await asyncio.sleep(0.1)  # let the job run before the connection closes
        return None

    async def send(m):
        out.append(m)

    await serve(receive, send, Svc())
    assert got == {"languages": ["en", "hi"], "prompt": "Standup with Ada."}


def test_languages_setting_is_read(tmp_path):
    from saras.settings import load_settings
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada"\n[speech]\nlanguages = ["EN", "hi"]\nwhisper_model = "large-v3"\n', encoding="utf-8")
    s = load_settings(str(cfg))
    assert s.languages == ("en", "hi") and s.whisper_model == "large-v3"


def test_replies_are_voiced_in_whole_pieces():
    from saras.speech.sentences import natural_chunks
    assert natural_chunks("Hi there, all good.") == ["Hi there, all good."]
    assert natural_chunks("One thing. Two things.") == ["One thing. Two things."]
    assert natural_chunks("One. Two. Three.") == ["One.", "Two. Three."]
    assert natural_chunks("") == []
