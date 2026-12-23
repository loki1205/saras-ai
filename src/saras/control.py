"""Local control channel so `saras say` and `saras leave` can reach the running `saras join`.

Listens on 127.0.0.1 only, requires a token that lives in the state file (owner-readable).
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

import aiohttp
from aiohttp import web

from .session import CallSession
from .settings import Settings
from .wav import read_wav_16k_mono


def state_file(settings: Settings) -> Path:
    return settings.state_dir / "current.json"


class ControlServer:
    def __init__(self, session: CallSession, settings: Settings, live=None):
        self.session, self.settings, self.live = session, settings, live  # live: Story 7's LiveControl, when taking part
        self.token = secrets.token_urlsafe(16)
        self._runner: web.AppRunner | None = None
        self.port = 0

    async def start(self, meeting_url: str = "", bot_id: str | None = None) -> None:
        app = web.Application()
        app.router.add_post("/say", self._say)
        app.router.add_post("/leave", self._leave)
        app.router.add_get("/status", self._status)
        for name in ("pause", "resume", "stop-notes"):
            app.router.add_post(f"/{name}", self._control(name.replace("-", "_")))
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        path = state_file(self.settings)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"port": self.port, "token": self.token, "pid": os.getpid(), "url": meeting_url}), encoding="utf-8")
        path.chmod(0o600)

    async def stop(self) -> None:
        state_file(self.settings).unlink(missing_ok=True)
        if self._runner:
            await self._runner.cleanup()

    def _auth(self, request: web.Request) -> None:
        if not secrets.compare_digest(request.headers.get("X-Saras-Token", ""), self.token):
            raise web.HTTPForbidden()

    async def _say(self, request: web.Request) -> web.Response:
        self._auth(request)
        body = await request.json()
        try:
            pcm = read_wav_16k_mono(body["path"])
        except (OSError, ValueError, KeyError, EOFError) as e:
            return web.json_response({"error": str(e)}, status=400)
        handle = await self.session.say(pcm)
        await handle.wait()
        return web.json_response({"ok": True, "seconds": len(pcm) / 32000})

    def _control(self, kind: str):
        async def handler(request: web.Request) -> web.Response:
            self._auth(request)
            if self.live is None:
                return web.json_response({"error": "Saras is only in this call to listen; pause, resume and stop-notes work in a meeting Saras attends."}, status=400)
            changed = await self.live.request(kind, source="cli")
            return web.json_response({"ok": True, "changed": changed})
        return handler

    async def _leave(self, request: web.Request) -> web.Response:
        self._auth(request)
        if self.live is not None:
            await self.live.request("leave", source="cli")
            return web.json_response({"ok": True})
        await self.session.close("saras leave")
        return web.json_response({"ok": True})

    async def _status(self, request: web.Request) -> web.Response:
        self._auth(request)
        return web.json_response({"closed": self.session.closed.is_set(), "joined": self.session.joined.is_set()})


class NoCurrentCall(Exception):
    pass


async def call_control(settings: Settings, method: str, path: str, body: dict | None = None) -> dict:
    sf = state_file(settings)
    if not sf.is_file():
        raise NoCurrentCall("No call in progress (start one with `saras join <meet-url>`).")
    state = json.loads(sf.read_text(encoding="utf-8"))
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600)) as http:
            async with http.request(
                method, f"http://127.0.0.1:{state['port']}{path}", json=body, headers={"X-Saras-Token": state["token"]}
            ) as resp:
                data = await resp.json()
                if resp.status >= 400:
                    raise RuntimeError(data.get("error", f"control request failed ({resp.status})"))
                return data
    except aiohttp.ClientConnectionError:
        sf.unlink(missing_ok=True)
        raise NoCurrentCall("The call is no longer running.") from None
