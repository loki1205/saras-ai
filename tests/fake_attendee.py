"""A fake Attendee: mimics the REST endpoints and the realtime audio websocket.

Scenarios: signed_in="joined" | "refused"; guest_auto_admit=True | False (then call .admit()).
After a bot is joined, the fake connects to the bot's websocket URL (like real Attendee) and
streams mixed audio; it records what it receives as bot output and models real-time playout.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import struct
import time

import aiohttp
from aiohttp import web

API_KEY = "test-key-123"


def sine_pcm(ms: int, freq: float = 300.0, rate: int = 16000) -> bytes:
    n = rate * ms // 1000
    return struct.pack(f"<{n}h", *(int(8000 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))


class FakeBot:
    def __init__(self, bot_id: str, payload: dict):
        self.id, self.payload = bot_id, payload
        self.state = "joining"
        self.events: list[dict] = []
        self.chats: list[str] = []
        self.incoming_chats: list[dict] = []  # what other participants typed
        self.left = False
        self.transcript: list[dict] = []
        self.participant_events: list[dict] = []
        self.ws_task: asyncio.Task | None = None

    @property
    def use_login(self) -> bool:
        return self.payload["google_meet_settings"]["use_login"]


class FakeAttendee:
    def __init__(self, signed_in: str = "joined", guest_auto_admit: bool = False, audio_interval: float = 0.005):
        self.signed_in, self.guest_auto_admit = signed_in, guest_auto_admit
        self.audio_interval = audio_interval
        self.bots: dict[str, FakeBot] = {}
        self.requests: list[tuple[str, str]] = []
        self.auth_headers: list[str] = []
        self.output_chunks: list[tuple[float, bytes]] = []  # (arrival time, pcm)
        self.playhead = 0.0  # when the already-received audio finishes playing
        self.drop_ws = asyncio.Event()
        self._runner: web.AppRunner | None = None
        self.url = ""
        self.input_audio_ms = 0
        self.audio_script: list[bytes] | None = None  # 100 ms chunks to play in order, then silence
        self._script_pos = 0

    async def start(self) -> str:
        app = web.Application()
        r = app.router
        r.add_post("/api/v1/bots", self._create)
        r.add_get("/api/v1/bots/{id}", self._get)
        r.add_post("/api/v1/bots/{id}/leave", self._leave)
        r.add_post("/api/v1/bots/{id}/send_chat_message", self._chat)
        r.add_get("/api/v1/bots/{id}/transcript", self._transcript)
        r.add_get("/api/v1/bots/{id}/chat_messages", self._chat_messages)
        r.add_get("/api/v1/bots/{id}/participant_events", self._pevents)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        return self.url

    async def stop(self) -> None:
        for b in self.bots.values():
            if b.ws_task:
                b.ws_task.cancel()
        if self._runner:
            await self._runner.cleanup()

    # ---- test controls ---------------------------------------------------------
    @property
    def last_bot(self) -> FakeBot:
        return list(self.bots.values())[-1]

    def admit(self) -> None:
        self._join(self.last_bot)

    def end_meeting(self) -> None:
        for b in self.bots.values():
            if b.state.startswith("joined"):
                b.state = "ended"

    def add_caption(self, speaker: str, text: str, ts_ms: int, dur_ms: int = 1500) -> None:
        self.last_bot.transcript.append(
            {"speaker_name": speaker, "timestamp_ms": ts_ms, "duration_ms": dur_ms, "transcription": {"transcript": text}}
        )

    def chat(self, sender: str, text: str) -> None:
        b = self.last_bot
        b.incoming_chats.append({"id": f"c{len(b.incoming_chats)}", "sender_name": sender, "text": text})

    def participant(self, name: str, kind: str = "join") -> None:
        b = self.last_bot
        b.participant_events.append(
            {"id": f"pe{len(b.participant_events)}", "participant_name": name, "participant_uuid": f"u-{name}",
             "event_type": kind, "timestamp_ms": len(b.participant_events) * 1000}
        )

    def drop_audio_connection(self) -> None:
        self.drop_ws.set()

    def playback_remaining(self) -> float:
        return max(0.0, self.playhead - time.monotonic())

    def output_pcm(self) -> bytes:
        return b"".join(c for _, c in self.output_chunks)

    # ---- bot lifecycle ---------------------------------------------------------
    def _join(self, bot: FakeBot) -> None:
        bot.state = "joined_recording"
        if bot.participant_events == []:
            bot.participant_events.append(
                {"id": "self", "participant_name": bot.payload["bot_name"], "participant_uuid": "u-bot",
                 "event_type": "join", "timestamp_ms": 0}
            )
        bot.ws_task = asyncio.create_task(self._stream_audio(bot))

    async def _settle(self, bot: FakeBot) -> None:
        await asyncio.sleep(0.03)
        if bot.state != "joining":  # a test already moved the bot on (e.g. to fatal_error): leave it
            return
        if bot.use_login:
            if self.signed_in == "refused":
                bot.state = "fatal_error"
                bot.events.append({"type": "could_not_join", "sub_type": "login_attempt_failed"})
            else:
                self._join(bot)
        elif self.guest_auto_admit:
            self._join(bot)
        else:
            bot.state = "waiting_room"

    async def _stream_audio(self, bot: FakeBot) -> None:
        url = bot.payload["websocket_settings"]["audio"]["url"]
        ts, tone = 0, sine_pcm(100)
        async with aiohttp.ClientSession() as http:
            while not bot.left and bot.state.startswith("joined"):
                self.drop_ws.clear()
                try:
                    async with http.ws_connect(url) as ws:
                        reader = asyncio.create_task(self._read_output(ws))
                        while not self.drop_ws.is_set() and bot.state.startswith("joined") and not ws.closed:
                            chunk = tone
                            if self.audio_script is not None:
                                chunk = (self.audio_script[self._script_pos] if self._script_pos < len(self.audio_script)
                                         else bytes(3200))
                                self._script_pos += 1
                            await ws.send_str(json.dumps({
                                "bot_id": bot.id, "trigger": "realtime_audio.mixed",
                                "data": {"chunk": base64.b64encode(chunk).decode(), "sample_rate": 16000, "timestamp_ms": ts},
                            }))
                            ts += 100
                            self.input_audio_ms += 100
                            await asyncio.sleep(self.audio_interval)
                        reader.cancel()
                        await ws.close()
                except aiohttp.ClientError:
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.02)

    async def _read_output(self, ws) -> None:
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            m = json.loads(msg.data)
            if m.get("trigger") == "realtime_audio.bot_output":
                pcm = base64.b64decode(m["data"]["chunk"])
                now = time.monotonic()
                self.output_chunks.append((now, pcm))
                self.playhead = max(self.playhead, now) + len(pcm) / 32000

    # ---- HTTP ------------------------------------------------------------------
    def _check(self, request: web.Request) -> None:
        self.requests.append((request.method, request.path))
        self.auth_headers.append(request.headers.get("Authorization", ""))
        if request.headers.get("Authorization") != f"Token {API_KEY}":
            raise web.HTTPUnauthorized()

    async def _create(self, request: web.Request) -> web.Response:
        self._check(request)
        payload = await request.json()
        bot = FakeBot(f"bot_{len(self.bots) + 1}", payload)
        self.bots[bot.id] = bot
        asyncio.create_task(self._settle(bot))
        return web.json_response({"id": bot.id, "state": bot.state}, status=201)

    def _bot(self, request: web.Request) -> FakeBot:
        self._check(request)
        try:
            return self.bots[request.match_info["id"]]
        except KeyError:
            raise web.HTTPNotFound() from None

    async def _get(self, request: web.Request) -> web.Response:
        b = self._bot(request)
        return web.json_response({"id": b.id, "state": b.state, "events": b.events})

    async def _leave(self, request: web.Request) -> web.Response:
        b = self._bot(request)
        b.left = True
        b.state = "ended"
        return web.json_response({"id": b.id, "state": "leaving"})

    async def _chat(self, request: web.Request) -> web.Response:
        b = self._bot(request)
        b.chats.append((await request.json())["message"])
        return web.json_response({})

    async def _chat_messages(self, request: web.Request) -> web.Response:
        return web.json_response({"results": self._bot(request).incoming_chats, "next": None})

    async def _transcript(self, request: web.Request) -> web.Response:
        return web.json_response(self._bot(request).transcript)

    async def _pevents(self, request: web.Request) -> web.Response:
        b = self._bot(request)
        page2 = getattr(self, "page2", None)
        if request.query.get("cursor") == "2":
            return web.json_response({"results": page2 or [], "next": None})
        nxt = f"{self.url}/api/v1/bots/{b.id}/participant_events?cursor=2" if page2 else None
        return web.json_response({"results": b.participant_events, "next": nxt})
