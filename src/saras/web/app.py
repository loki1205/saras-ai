"""The local web app: FastAPI endpoints for the React pages, served from the daemon's own port.

It listens on localhost only. On top of that every request must carry a localhost Host header (so a
web page on the internet cannot reach it through DNS tricks) and a state-changing request must come
from the same origin.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import tempfile
import time
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse

from ..auto.commands import skip_meeting, short
from ..auto.model import ACTIVE, CANCELLED, Meeting
from ..auto.store import JobStore
from ..briefing import outbox
from ..live import LiveControl
from ..settings import ConfigError, Settings, load_settings
from ..speech.types import SpeechService
from ..speech.voice import VoiceSampleError, VoiceStore, check_sample, load_sample, set_voice, voice_marker
from ..types import SAMPLE_RATE
from ..work.config_edit import set_value
from ..work.notes import Note, NotesStore
from ..work.repos import normalise, read_repos, write_repos
from ..work.update import cancel_update, clear_cancel, save_edit, update_details

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
UI_DIR = Path(__file__).resolve().parents[3] / "ui" / "dist"
VOICE_SCRIPT = ("Hello, this is my voice. I am reading a short passage so that Saras can speak like me. "
                "The quick brown fox jumps over the lazy dog, and then walks slowly back home. "
                "Yesterday I fixed a few bugs, today I will review two pull requests, and nothing is blocking me. "
                "If you have a question about my work, please ask, and I will answer as soon as I can.")
HEAR_TEXT = "Hi, this is Saras speaking in the owner's voice. The update is ready and nothing is blocking."


@dataclass
class WebContext:
    """Everything the endpoints need. Tests pass fakes; the daemon passes the real things."""

    settings: Settings
    store: JobStore
    config_path: Path | None = None
    live: Callable[[], LiveControl | None] = lambda: None
    voice_store: Callable[[], VoiceStore] | None = None
    speech: Callable[[], SpeechService] | None = None
    regenerate: Callable[[], Awaitable[None]] | None = None  # prepare the update again, ignoring edits
    clock: Callable[[], float] = time.time
    ui_dir: Path = UI_DIR
    daemon_running: bool = True
    notes: Callable[[], NotesStore] = field(default=None)  # type: ignore[assignment]

    def __post_init__(self):
        if self.notes is None:
            self.notes = lambda: NotesStore(self.settings.notes_db)

    def fresh_settings(self) -> Settings:
        return load_settings(self.config_path) if self.config_path else self.settings


def _bad(msg: str, status: int = 400):
    raise HTTPException(status, msg)


def _meeting_json(ctx: WebContext, m: Meeting) -> dict:
    tz = ctx.settings.owner.time_zone
    jobs = {j.kind: j.due for j in ctx.store.jobs_of(m.id) if j.state == "pending"}
    return {"id": m.id, "code": short(m.id), "title": m.title, "url": m.url, "when": m.when(tz), "start": m.start, "end": m.end,
            "state": m.state, "reason": m.reason, "join_mode": m.join_mode, "notetaker_only": m.notetaker_only,
            "source": m.source, "jobs": jobs, "can_skip": m.state in ACTIVE and m.state != "running"}


def _note_json(n: Note) -> dict:
    return {"id": n.id, "created": n.created.isoformat(), "text": n.text, "blocker": n.blocker,
            "cleared": n.cleared.isoformat() if n.cleared else None, "active_blocker": n.active_blocker}


def wav_bytes(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def create_app(ctx: WebContext) -> FastAPI:
    app = FastAPI(title="Saras", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def localhost_only(request: Request, call_next):
        host = urlparse("//" + (request.headers.get("host") or "")).hostname or ""
        if host not in LOCAL_HOSTS:
            return JSONResponse({"error": "Saras only answers on localhost."}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).hostname not in {"127.0.0.1", "localhost", "::1"}:
                return JSONResponse({"error": "Cross-site requests are not allowed."}, status_code=403)
        return await call_next(request)

    # ---- overview --------------------------------------------------------------------

    @app.get("/api/status")
    async def status():
        s = ctx.settings
        live = ctx.live()
        upcoming = [m for m in ctx.store.meetings(since=ctx.clock()) if m.state in ACTIVE]
        return {"owner": {"name": s.owner.name, "email": s.owner.email, "time_zone": s.owner.time_zone},
                "daemon": ctx.daemon_running, "live": live is not None,
                "next": _meeting_json(ctx, upcoming[0]) if upcoming else None}

    # ---- upcoming ----------------------------------------------------------------------

    @app.get("/api/meetings")
    async def meetings():
        now = ctx.clock()
        return [_meeting_json(ctx, m) for m in ctx.store.meetings(since=now) if m.state != CANCELLED]

    @app.post("/api/meetings/{mid}/skip")
    async def skip(mid: str):
        try:
            m = skip_meeting(ctx.store, mid, ctx.clock())
        except ValueError as e:
            _bad(str(e), 404 if "No upcoming" in str(e) else 409)
        return _meeting_json(ctx, m)

    @app.post("/api/meetings/{mid}/options")
    async def options(mid: str, request: Request):
        body = await request.json()
        if ctx.store.get_meeting(mid) is None:
            _bad("No such meeting.", 404)
        try:
            ctx.store.set_options(mid, body.get("join_mode"), body.get("notetaker_only") if "notetaker_only" in body else None)
        except ValueError as e:
            _bad(str(e))
        return _meeting_json(ctx, ctx.store.get_meeting(mid))

    # ---- live --------------------------------------------------------------------------

    @app.get("/api/live")
    async def live_state():
        live = ctx.live()
        return live.snapshot() if live else {"live": False}

    @app.post("/api/live/{action}")
    async def live_control(action: str):
        kind = action.replace("-", "_")
        if kind not in ("pause", "resume", "stop_notes", "leave"):
            _bad("Unknown control.", 404)
        live = ctx.live()
        if live is None:
            _bad("Saras is not in a meeting right now.", 409)
        changed = await live.request(kind, source="page")
        return {"ok": True, "changed": changed, **live.snapshot()}

    @app.get("/api/live/events")
    async def live_events(count: int = 0):
        """Server-sent events for the Live page: a snapshot every second (`count` limits it, for tests)."""
        async def gen():
            sent = 0
            while True:
                live = ctx.live()
                yield f"data: {json.dumps(live.snapshot() if live else {'live': False})}\n\n"
                sent += 1
                if count and sent >= count:
                    return
                await asyncio.sleep(1)
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    # ---- update ------------------------------------------------------------------------

    @app.get("/api/update")
    async def get_update():
        return update_details(ctx.settings.update_path)

    @app.put("/api/update")
    async def put_update(request: Request):
        try:
            save_edit(ctx.settings.update_path, str((await request.json()).get("text", "")))
        except ValueError as e:
            _bad(str(e))
        return update_details(ctx.settings.update_path)

    @app.post("/api/update/cancel")
    async def cancel():
        cancel_update(ctx.settings.update_path)
        return update_details(ctx.settings.update_path)

    @app.post("/api/update/restore")
    async def restore():
        clear_cancel(ctx.settings.update_path)
        return update_details(ctx.settings.update_path)

    @app.post("/api/update/regenerate")
    async def regenerate():
        if ctx.regenerate is None:
            _bad("Regenerating needs GEMINI_API_KEY.", 409)
        clear_cancel(ctx.settings.update_path)
        try:
            await ctx.regenerate()
        except ConfigError as e:
            _bad(str(e), 409)
        return update_details(ctx.settings.update_path)

    # ---- notes -------------------------------------------------------------------------

    @app.get("/api/notes")
    async def list_notes(days: int = 30):
        store = ctx.notes()
        try:
            return [_note_json(n) for n in reversed(store.recent(max(1, min(days, 365))))]
        finally:
            store.close()

    @app.post("/api/notes")
    async def add_note(request: Request):
        body = await request.json()
        store = ctx.notes()
        try:
            return _note_json(store.add(str(body.get("text", "")), bool(body.get("blocker"))))
        except ValueError as e:
            _bad(str(e))
        finally:
            store.close()

    @app.post("/api/notes/{note_id}/clear")
    async def clear_note(note_id: int):
        store = ctx.notes()
        try:
            return _note_json(store.clear(note_id))
        except ValueError as e:
            _bad(str(e), 404 if "No note" in str(e) else 409)
        finally:
            store.close()

    @app.post("/api/blockers/clear")
    async def clear_blockers():
        store = ctx.notes()
        try:
            ids = [n.id for n in store.active_blockers()]
            for i in ids:
                store.clear(i)
            return {"cleared": len(ids)}
        finally:
            store.close()

    # ---- voice -------------------------------------------------------------------------

    @app.get("/api/voice/script")
    async def voice_script():
        return {"script": VOICE_SCRIPT, "min_seconds": 10, "max_seconds": 30}

    async def _sample(request: Request) -> Path:
        data = await request.body()
        if not data:
            _bad("No audio was sent.")
        kind = request.headers.get("content-type", "audio/wav").split(";")[0].strip().lower()
        suffix = {"audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav", "audio/mpeg": ".mp3", "audio/mp3": ".mp3",
                  "audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a",
                  "audio/flac": ".flac"}.get(kind, ".wav")
        d = Path(tempfile.mkdtemp(prefix="saras-sample-"))
        path = d / f"sample{suffix}"
        path.write_bytes(data)
        return path

    def _cleanup(path: Path) -> None:
        path.unlink(missing_ok=True)
        path.parent.rmdir()

    @app.post("/api/voice/check")
    async def voice_check(request: Request):
        """The quality check from Story 2, without uploading anything."""
        path = await _sample(request)
        try:
            r = check_sample(load_sample(path))
        except VoiceSampleError as e:
            _bad(str(e))
        finally:
            _cleanup(path)
        return {"ok": True, "seconds": round(r.seconds, 1), "rms_dbfs": round(r.rms_dbfs, 1)}

    @app.post("/api/voice")
    async def voice_save(request: Request):
        if ctx.voice_store is None:
            _bad("Modal is not set up, so the voice cannot be stored (see OWNER-SETUP.md, C3).", 409)
        path = await _sample(request)
        try:
            r = await asyncio.to_thread(set_voice, path, ctx.voice_store(), voice_marker(ctx.settings))
        except VoiceSampleError as e:
            _bad(str(e))
        finally:
            _cleanup(path)
        return {"ok": True, "seconds": round(r.seconds, 1), "rms_dbfs": round(r.rms_dbfs, 1)}

    @app.post("/api/voice/hear")
    async def voice_hear(request: Request):
        if ctx.speech is None:
            _bad("The speech service is not available (run `saras warm`, or start the daemon with Modal set up).", 409)
        try:
            text = str((await request.json()).get("text") or HEAR_TEXT)[:300]
        except json.JSONDecodeError:
            text = HEAR_TEXT
        speech = ctx.speech()
        try:
            pcm = b"".join([c async for c in speech.speak(text)])
        except Exception as e:
            _bad(f"Could not make the test sentence: {e}", 502)
        finally:
            await speech.close()
        return Response(wav_bytes(pcm), media_type="audio/wav")

    # ---- briefings ---------------------------------------------------------------------

    @app.get("/api/briefings")
    async def briefings():
        out = []
        cutoff = ctx.clock() - 30 * 86400
        for i in reversed(outbox.list_ids(ctx.settings)):
            saved = outbox.load(ctx.settings, i)
            if saved and float(saved.status.get("created_at", 0)) >= cutoff:
                out.append({"id": i, "subject": saved.subject, "created_at": saved.status.get("created_at"), "sent": saved.sent})
        return out

    @app.get("/api/briefings/{bid}")
    async def briefing(bid: str):
        if not re.fullmatch(r"[\w.\-]+", bid):
            _bad("Bad id.", 404)
        saved = outbox.load(ctx.settings, bid)
        if saved is None:
            _bad("No such briefing.", 404)
        return {"id": bid, "subject": saved.subject, "html": saved.html, "text": saved.text, "transcript": saved.transcript,
                "sent": saved.sent}

    # ---- settings ----------------------------------------------------------------------

    def _settings_json() -> dict:
        s = ctx.fresh_settings()
        return {"repos": list(s.github_repos), "display_names": list(s.owner.display_names), "max_chime_ins": s.max_chime_ins,
                "gpu_monthly_limit_usd": s.monthly_limit_usd, "gemini_cost_cap_usd": s.meeting_cost_cap_usd,
                "keep_meetings": s.keep_meetings, "eval_capture": s.eval_capture, "owner": {"name": s.owner.name, "email": s.owner.email}}

    @app.get("/api/settings")
    async def get_settings():
        return _settings_json()

    @app.put("/api/settings")
    async def put_settings(request: Request):
        if ctx.config_path is None:
            _bad("No saras.toml to write to.", 409)
        body = await request.json()
        cfg = ctx.config_path
        try:
            if "repos" in body:
                write_repos(cfg, [normalise(r) for r in body["repos"]])
            if "display_names" in body:
                names = [str(n).strip() for n in body["display_names"] if str(n).strip()]
                if not names:
                    _bad("Add at least one display name.")
                set_value(cfg, "owner", "display_names", names)
            if "max_chime_ins" in body:
                n = int(body["max_chime_ins"])
                if not 0 <= n <= 20:
                    _bad("Chime-ins must be between 0 and 20.")
                set_value(cfg, "brain", "max_chime_ins", n)
            for key, section, name, top in (("gemini_cost_cap_usd", "brain", "cost_cap_usd", 100.0),
                                            ("gpu_monthly_limit_usd", "speech", "monthly_limit_usd", 10000.0)):
                if key in body:
                    v = float(body[key])
                    if not 0 <= v <= top:
                        _bad(f"{key.replace('_', ' ')} must be between 0 and {top:g}.")
                    set_value(cfg, section, name, v)
            if "keep_meetings" in body:
                set_value(cfg, None, "keep_meetings", bool(body["keep_meetings"]))
            if "eval_capture" in body:
                set_value(cfg, None, "eval_capture", bool(body["eval_capture"]))
        except (ValueError, TypeError) as e:
            _bad(str(e))
        return {**_settings_json(), "restart_needed": True}

    # ---- the React app -----------------------------------------------------------------

    @app.get("/{path:path}")
    async def ui(path: str):
        if path.startswith("api/"):
            _bad("Not found.", 404)
        root = ctx.ui_dir
        if root.is_dir():
            target = (root / path).resolve()
            if path and target.is_file() and root.resolve() in target.parents:
                return FileResponse(target)
            if (root / "index.html").is_file():
                return FileResponse(root / "index.html")
        return HTMLResponse("<h1>Saras</h1><p>The page has not been built yet. In the repo folder run "
                            "<code>cd ui &amp;&amp; npm install &amp;&amp; npm run build</code>, then reload.</p>")

    return app
