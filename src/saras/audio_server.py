"""Realtime audio websocket server that Attendee connects to.

Incoming:  {"trigger": "realtime_audio.mixed", "bot_id": ..., "data": {"chunk": <b64 pcm16>, "timestamp_ms": ...}}
Outgoing:  {"trigger": "realtime_audio.bot_output", "data": {"chunk": <b64 pcm16>, "sample_rate": 16000}}
"""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
from collections.abc import AsyncIterator

from aiohttp import WSMsgType, web

from .adapter import PcmSource, SpeechHandle
from .logs import log
from .types import BYTES_PER_SAMPLE, SAMPLE_RATE, AudioFrame, EventBus

CHUNK_MS = 100  # outgoing chunk size
MAX_AHEAD_MS = 200  # never have more than this queued ahead of real time
CHUNK_BYTES = SAMPLE_RATE * BYTES_PER_SAMPLE * CHUNK_MS // 1000
RECONNECT_WAIT_S = 5.0


class AudioNotConnected(Exception):
    pass


class Speech(SpeechHandle):
    def __init__(self) -> None:
        self._stopped = False
        self._done = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.error: Exception | None = None

    def stop(self) -> None:
        self._stopped = True
        if self.task and not self.task.done():
            self.task.cancel()
        self._done.set()

    @property
    def stopped(self) -> bool:
        return self._stopped

    async def wait(self) -> None:
        await self._done.wait()
        if self.error:
            raise self.error


async def _chunks(source: PcmSource) -> AsyncIterator[bytes]:
    if isinstance(source, (bytes, bytearray)):
        yield bytes(source)
    elif hasattr(source, "__aiter__"):
        async for part in source:  # type: ignore[union-attr]
            yield part
    else:
        for part in source:  # type: ignore[union-attr]
            yield part
            await asyncio.sleep(0)


class RealtimeAudioServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765, token: str | None = None):
        self.host, self.port = host, port
        self.token = token or secrets.token_urlsafe(16)
        self.frames: EventBus[AudioFrame] = EventBus(maxsize=1000, drop_oldest=True)
        self._ws: web.WebSocketResponse | None = None
        self._connected = asyncio.Event()
        self._runner: web.AppRunner | None = None
        self._speak_lock = asyncio.Lock()
        self.connections = 0
        self.bot_id: str | None = None

    @property
    def path(self) -> str:
        return f"/audio/{self.token}"

    async def start(self) -> int:
        app = web.Application()
        app.router.add_get("/audio/{token}", self._handle)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]  # real port when 0 was asked
        log.info("realtime audio server listening on %s:%s", self.host, self.port)
        return self.port

    async def stop(self) -> None:
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        self.frames.close()

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        if not secrets.compare_digest(request.match_info["token"], self.token):
            return web.Response(status=403)
        ws = web.WebSocketResponse(max_msg_size=8 * 1024 * 1024)
        await ws.prepare(request)
        # Attendee reconnecting: the newest connection wins.
        old, self._ws = self._ws, ws
        if old is not None and not old.closed:
            await old.close()
        self.connections += 1
        self._connected.set()
        log.info("audio connection from Attendee (#%d)", self.connections)
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    self._on_message(msg.data)
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            if self._ws is ws:
                self._ws = None
                self._connected.clear()
                log.info("audio connection from Attendee closed")
        return ws

    def _on_message(self, text: str) -> None:
        try:
            msg = json.loads(text)
            if msg.get("trigger") != "realtime_audio.mixed":
                return
            if self.bot_id and msg.get("bot_id") not in (None, self.bot_id):
                return
            data = msg["data"]
            rate = int(data.get("sample_rate", SAMPLE_RATE))
            self.frames.publish(
                AudioFrame(base64.b64decode(data["chunk"]), int(data.get("timestamp_ms", 0)), rate)
            )
        except (ValueError, KeyError, TypeError):
            log.warning("ignoring malformed audio message")

    def audio_frames(self) -> AsyncIterator[AudioFrame]:
        return self.frames.subscribe()

    async def _send(self, pcm: bytes) -> None:
        payload = json.dumps(
            {
                "trigger": "realtime_audio.bot_output",
                "data": {"chunk": base64.b64encode(pcm).decode(), "sample_rate": SAMPLE_RATE},
            }
        )
        for _ in range(2):
            if not self.connected:
                try:
                    await asyncio.wait_for(self._connected.wait(), RECONNECT_WAIT_S)
                except TimeoutError:
                    raise AudioNotConnected("Attendee's audio connection is not up") from None
            try:
                await self._ws.send_str(payload)  # type: ignore[union-attr]
                return
            except (ConnectionResetError, RuntimeError):
                self._connected.clear()
        raise AudioNotConnected("could not send audio to Attendee")

    async def speak(self, pcm_stream: PcmSource) -> Speech:
        handle = Speech()
        handle.task = asyncio.create_task(self._run_speech(handle, pcm_stream))
        return handle

    async def _run_speech(self, handle: Speech, source: PcmSource) -> None:
        loop = asyncio.get_running_loop()
        try:
            async with self._speak_lock:  # one voice at a time; later speech queues behind
                buf = bytearray()
                t0, sent_ms = loop.time(), 0.0
                aiter = _chunks(source)

                async def send_ready(final: bool) -> None:
                    nonlocal t0, sent_ms
                    while len(buf) >= CHUNK_BYTES or (final and buf):
                        chunk = bytes(buf[:CHUNK_BYTES])
                        del buf[:CHUNK_BYTES]
                        if len(chunk) % 2:
                            chunk += b"\x00"
                        lead = sent_ms - (loop.time() - t0) * 1000
                        if lead < 0:  # source was slower than real time: restart the clock
                            t0, sent_ms, lead = loop.time(), 0.0, 0.0
                        # sending now must leave at most MAX_AHEAD_MS queued
                        wait = lead + CHUNK_MS - MAX_AHEAD_MS
                        if wait > 0:
                            await asyncio.sleep(wait / 1000)
                        await self._send(chunk)
                        sent_ms += len(chunk) / BYTES_PER_SAMPLE / SAMPLE_RATE * 1000

                async for part in aiter:
                    buf.extend(part)
                    await send_ready(final=False)
                await send_ready(final=True)
        except asyncio.CancelledError:
            pass  # stop(): we simply stop sending
        except AudioNotConnected as e:
            handle.error = e
            log.error("speak failed: %s", e)
        finally:
            handle._done.set()
