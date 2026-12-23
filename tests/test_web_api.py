"""Story 7: every endpoint of the local web app, with fakes for the speech service, Modal and Gemini."""

import dataclasses
import io
import json
import math
import struct
import wave

import pytest
from fastapi.testclient import TestClient

from saras.auto.model import Meeting, job_times
from saras.auto.store import JobStore
from saras.briefing import outbox
from saras.speech.fake import FakeSpeechService
from saras.speech.voice import VoiceStore
from saras.web.app import WebContext, create_app
from tests.briefing_fixtures import sample_record
from tests.fakes_auto import BASE

TOML = '''[owner]
name = "Ada Example"
email = "ada@example.com"
display_names = ["Ada"]

[brain]
max_chime_ins = 3
'''


def sine_wav(seconds=12, amp=8000) -> bytes:
    rate = 16000
    n = rate * seconds
    frames = struct.pack(f"<{n}h", *(int(amp * math.sin(2 * math.pi * 220 * i / rate)) for i in range(n)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


class FakeVoiceStore(VoiceStore):
    def __init__(self):
        self.put_files = []

    def put(self, wav_path):
        self.put_files.append(wav_path.read_bytes())


class FakeLive:
    def __init__(self):
        self.calls = []

    async def request(self, kind, who="", source="page"):
        self.calls.append((kind, source))
        return True

    def snapshot(self):
        return {"live": True, "title": "Standup", "mode": "stand-in", "paused": False, "notes_stopped": False,
                "elapsed_seconds": 5, "transcript": []}


@pytest.fixture
def env(settings, tmp_path):
    cfg = tmp_path / "saras.toml"
    cfg.write_text(TOML, encoding="utf-8")
    s = dataclasses.replace(settings, update_path=tmp_path / "update.md", github_repos=("a/b",))
    store = JobStore(":memory:")
    ctx = WebContext(s, store, cfg, clock=lambda: BASE, voice_store=FakeVoiceStore,
                     speech=lambda: FakeSpeechService(sentence_ms=100), ui_dir=tmp_path / "no-ui")
    ctx.fake_voice = FakeVoiceStore()
    ctx.voice_store = lambda: ctx.fake_voice
    client = TestClient(create_app(ctx), base_url="http://127.0.0.1:8787")
    yield client, ctx
    store.close()


def add_meeting(ctx, mid="m1", title="Standup", start=BASE + 7200):
    ctx.store.put_meeting(Meeting(mid, title, "https://meet.google.com/abc-defg-hij", start, start + 1800))
    ctx.store.replace_jobs(mid, job_times(start, 60, 3))


def test_only_localhost_may_ask(env):
    client, _ = env
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/status", headers={"host": "saras.example.com"}).status_code == 403
    assert client.get("/api/status", headers={"host": "localhost:8787"}).status_code == 200
    r = client.post("/api/update/cancel", headers={"origin": "https://evil.example.com"})
    assert r.status_code == 403


def test_status_and_unbuilt_ui(env):
    client, ctx = env
    add_meeting(ctx)
    j = client.get("/api/status").json()
    assert j["owner"]["name"] == "Ada Example" and j["live"] is False and j["next"]["title"] == "Standup"
    page = client.get("/")
    assert page.status_code == 200 and "npm run build" in page.text
    assert client.get("/api/nothing").status_code == 404


def test_the_built_ui_is_served(env, tmp_path):
    client, ctx = env
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "index.html").write_text("<div id=root>app</div>", encoding="utf-8")
    (tmp_path / "ui" / "x.js").write_text("console.log(1)", encoding="utf-8")
    ctx.ui_dir = tmp_path / "ui"
    assert "app" in client.get("/").text and "app" in client.get("/update").text
    assert client.get("/x.js").text == "console.log(1)"
    assert "app" in client.get("/../../etc/passwd").text  # no way out of the folder: it falls back to the app


def test_upcoming_skip_and_options(env):
    client, ctx = env
    add_meeting(ctx)
    [m] = client.get("/api/meetings").json()
    assert m["title"] == "Standup" and m["join_mode"] == "signed_in" and m["notetaker_only"] is False and "prepare" in m["jobs"]
    r = client.post("/api/meetings/m1/options", json={"join_mode": "guest", "notetaker_only": True}).json()
    assert r["join_mode"] == "guest" and r["notetaker_only"] is True
    assert ctx.store.get_meeting("m1").join_mode == "guest"
    assert client.post("/api/meetings/m1/options", json={"join_mode": "robot"}).status_code == 400
    assert client.post("/api/meetings/nope/options", json={}).status_code == 404
    assert client.post("/api/meetings/m1/skip").json()["state"] == "skipped"
    assert client.post("/api/meetings/m1/skip").status_code == 409
    assert client.post("/api/meetings/zzz/skip").status_code == 404


def test_live_page_and_controls(env):
    client, ctx = env
    assert client.get("/api/live").json() == {"live": False}
    assert client.post("/api/live/pause").status_code == 409
    live = FakeLive()
    ctx.live = lambda: live
    assert client.get("/api/live").json()["title"] == "Standup"
    for action in ("pause", "resume", "stop-notes", "leave"):
        assert client.post(f"/api/live/{action}").json()["ok"]
    assert live.calls == [("pause", "page"), ("resume", "page"), ("stop_notes", "page"), ("leave", "page")]
    assert client.post("/api/live/dance").status_code == 404
    events = client.get("/api/live/events?count=2")
    assert events.text.count("data: ") == 2 and '"mode": "stand-in"' in events.text


def test_update_edit_cancel_regenerate(env):
    client, ctx = env
    path = ctx.settings.update_path
    assert client.get("/api/update").json()["exists"] is False
    r = client.put("/api/update", json={"text": "Yesterday: login fix.\nToday: CI."}).json()
    assert r["text"].startswith("Yesterday") and r["exists"]
    assert client.put("/api/update", json={"text": "  "}).status_code == 400
    from saras.work.update import spoken_update
    assert spoken_update(path).startswith("Yesterday")
    # editing a prepared update keeps the header and counts as edited
    from saras.work.update import render_file
    from datetime import datetime
    path.write_text(render_file("Original body.", datetime(2026, 1, 5, 9, 0), "2 GitHub items"), encoding="utf-8")
    d = client.get("/api/update").json()
    assert d["edited"] is False and d["sources"] == "2 GitHub items" and d["prepared"].startswith("2026-01-05")
    d = client.put("/api/update", json={"text": "My words."}).json()
    assert d["edited"] is True and d["text"] == "My words." and d["sources"] == "2 GitHub items"
    # cancel: Saras is told to skip the update; restore and editing bring it back
    assert client.post("/api/update/cancel").json()["cancelled"] is True
    assert "cancelled the update" in spoken_update(path)
    assert client.post("/api/update/restore").json()["cancelled"] is False
    client.post("/api/update/cancel")
    assert client.put("/api/update", json={"text": "Back again."}).json()["cancelled"] is False
    # regenerate
    assert client.post("/api/update/regenerate").status_code == 409  # no Gemini here

    async def regen():
        path.write_text("Fresh body.\n", encoding="utf-8")
    ctx.regenerate = regen
    client.post("/api/update/cancel")
    d = client.post("/api/update/regenerate").json()
    assert d["text"] == "Fresh body." and d["cancelled"] is False


def test_a_cancelled_update_is_not_overwritten_by_the_next_prepare(env):
    import asyncio
    from saras.brain.llm import ScriptedLLM
    from saras.work.notes import NotesStore
    from saras.work.prepare import prepare
    from saras.work.update import cancel_update
    _, ctx = env
    cancel_update(ctx.settings.update_path)
    res = asyncio.run(prepare(ctx.settings, None, NotesStore(":memory:"), ScriptedLLM()))
    assert res.written is False and not ctx.settings.update_path.exists()


def test_notes_and_blockers(env):
    client, _ = env
    n = client.post("/api/notes", json={"text": "Mention the audit"}).json()
    b = client.post("/api/notes", json={"text": "Waiting on keys", "blocker": True}).json()
    b2 = client.post("/api/notes", json={"text": "Flaky CI", "blocker": True}).json()
    assert client.post("/api/notes", json={"text": " "}).status_code == 400
    assert [x["text"] for x in client.get("/api/notes").json()] == ["Flaky CI", "Waiting on keys", "Mention the audit"]
    assert client.post(f"/api/notes/{b['id']}/clear").json()["cleared"]
    assert client.post(f"/api/notes/{b['id']}/clear").status_code == 409
    assert client.post(f"/api/notes/{n['id']}/clear").status_code == 409
    assert client.post("/api/notes/999/clear").status_code == 404
    assert client.post("/api/blockers/clear").json() == {"cleared": 1}
    assert not any(x["active_blocker"] for x in client.get("/api/notes").json()) and b2["blocker"]


def test_voice_check_upload_and_hear_it(env):
    client, ctx = env
    assert "voice" in client.get("/api/voice/script").json()["script"].lower()
    good = sine_wav(12)
    r = client.post("/api/voice/check", content=good, headers={"content-type": "audio/wav"}).json()
    assert r["ok"] and r["seconds"] == 12.0
    assert client.post("/api/voice/check", content=sine_wav(3), headers={"content-type": "audio/wav"}).status_code == 400
    assert client.post("/api/voice/check", content=sine_wav(12, amp=10), headers={"content-type": "audio/wav"}).status_code == 400
    assert client.post("/api/voice/check", content=b"", headers={"content-type": "audio/wav"}).status_code == 400
    assert client.post("/api/voice", content=sine_wav(3), headers={"content-type": "audio/wav"}).status_code == 400
    assert ctx.fake_voice.put_files == []
    assert client.post("/api/voice", content=good, headers={"content-type": "audio/wav"}).json()["ok"]
    assert len(ctx.fake_voice.put_files) == 1
    hear = client.post("/api/voice/hear", json={})
    assert hear.status_code == 200 and hear.headers["content-type"] == "audio/wav" and hear.content[:4] == b"RIFF"
    ctx.speech = None
    assert client.post("/api/voice/hear", json={}).status_code == 409
    ctx.voice_store = None
    assert client.post("/api/voice", content=good, headers={"content-type": "audio/wav"}).status_code == 409


def test_briefings_list_and_open(env):
    import time
    client, ctx = env
    s = ctx.settings
    from saras.briefing.builder import build_briefing
    import asyncio
    from saras.brain.llm import ScriptedLLM
    rec = sample_record()
    b = asyncio.run(build_briefing(rec, ScriptedLLM(default={"summary": ["Talked."], "needs_you": [], "action_items": [], "glosses": []}), s))
    outbox.save(s, "20260105-090000-abc", rec, b)
    old = outbox.save(s, "20250101-090000-old", rec, b)
    outbox.update_status(old, created_at=time.time() - 40 * 86400)
    ctx.clock = lambda: time.time()
    ids = [x["id"] for x in client.get("/api/briefings").json()]
    assert ids == ["20260105-090000-abc"]
    one = client.get("/api/briefings/20260105-090000-abc").json()
    assert one["subject"] and "<" in one["html"] and one["transcript"]
    assert client.get("/api/briefings/nope").status_code == 404
    assert client.get("/api/briefings/..%2Fsecret").status_code in (404, 400)


def test_settings_read_and_write(env):
    client, ctx = env
    got = client.get("/api/settings").json()
    assert got["display_names"] == ["Ada"] and got["max_chime_ins"] == 3 and got["keep_meetings"] is False
    r = client.put("/api/settings", json={"repos": ["https://github.com/Foo/bar", "x/y"], "display_names": ["Ada", "Ada E"],
                                          "max_chime_ins": 5, "gemini_cost_cap_usd": 0.75, "gpu_monthly_limit_usd": 12,
                                          "keep_meetings": True, "eval_capture": True}).json()
    assert r["restart_needed"] and r["repos"] == ["Foo/bar", "x/y"] and r["display_names"] == ["Ada", "Ada E"]
    from saras.settings import load_settings
    s = load_settings(ctx.config_path, env={})
    assert (s.max_chime_ins, s.meeting_cost_cap_usd, s.monthly_limit_usd, s.keep_meetings) == (5, 0.75, 12.0, True)
    assert s.eval_capture is True and r["eval_capture"] is True
    assert client.put("/api/settings", json={"eval_capture": False}).json()["eval_capture"] is False
    assert got["eval_capture"] is False
    assert s.owner.display_names == ("Ada", "Ada E") and s.github_repos == ("Foo/bar", "x/y")
    assert client.put("/api/settings", json={"max_chime_ins": 99}).status_code == 400
    assert client.put("/api/settings", json={"display_names": [" "]}).status_code == 400
    assert client.put("/api/settings", json={"repos": ["not a repo"]}).status_code == 400
    assert client.put("/api/settings", json={"gemini_cost_cap_usd": "lots"}).status_code == 400
    assert "[owner]" in ctx.config_path.read_text(encoding="utf-8")


def test_the_react_app_is_part_of_the_repo_and_builds_into_the_folder_the_server_reads():
    from pathlib import Path
    from saras.web.app import UI_DIR
    root = Path(__file__).resolve().parents[1] / "ui"
    assert UI_DIR == root / "dist"
    pages = {p.stem for p in (root / "src" / "pages").glob("*.jsx")}
    assert pages == {"Upcoming", "Live", "Update", "Notes", "Voice", "Briefings", "Settings"}
    assert "viewport" in (root / "index.html").read_text(encoding="utf-8")  # phone-sized layout
    assert "@media" in (root / "src" / "style.css").read_text(encoding="utf-8") and "minmax(140px" in (root / "src" / "style.css").read_text(encoding="utf-8")


def test_a_browser_recording_at_48k_passes_the_check(env):
    """The page encodes what the microphone gave (usually 44.1 or 48 kHz) as a WAV; the server resamples it."""
    client, _ = env
    rate, n = 48000, 48000 * 12
    frames = struct.pack(f"<{n}h", *(int(8000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(n)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    r = client.post("/api/voice/check", content=buf.getvalue(), headers={"content-type": "audio/wav"})
    assert r.status_code == 200 and r.json()["seconds"] == 12.0
