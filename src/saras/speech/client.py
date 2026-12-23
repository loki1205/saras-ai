"""SpeechService that talks to the Modal speech app over one websocket per meeting."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from contextlib import suppress

import aiohttp

from ..logs import log
from .protocol import SECRET_HEADER, b64
from .types import SpeechService, Transcription




def _short(err: Exception) -> str:
    """What went wrong, in a few words, for the retry line (never includes headers or the secret)."""
    if isinstance(err, aiohttp.WSServerHandshakeError):
        return f"HTTP {err.status}"
    return f"{type(err).__name__}: {str(err)[:120]}"

class SpeechError(RuntimeError):
    pass


class ModalSpeechService(SpeechService):
    def __init__(self, url: str, secret: str, connect_timeout: float = 300.0, request_timeout: float = 120.0,
                 on_activity=None):
        if not url:
            raise SpeechError("The speech app is not running yet. Run `saras warm` first: it sets up the speech app in your Modal account (a few minutes the first time) and starts the GPU. Then try again. (Or use --local for a generic voice on this computer.)")
        if not secret:
            raise SpeechError("SARAS_SPEECH_SECRET is not set. Put it in .env (see docs/speech.md).")
        self.url, self.secret = url, secret
        self.connect_timeout, self.request_timeout = connect_timeout, request_timeout
        self.on_activity = on_activity
        self.languages: tuple[str, ...] = ()  # languages to expect (helps accented English); empty: any
        self.prompt = ""  # names to expect, set by the meeting as people join
        self._http: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self._queues: dict[int, asyncio.Queue] = {}
        self._next_id = 0
        self._lock = asyncio.Lock()

    async def _connect(self) -> aiohttp.ClientWebSocketResponse:
        async with self._lock:
            if self._ws is not None and not self._ws.closed:
                return self._ws
            self._http = self._http or aiohttp.ClientSession()
            deadline = asyncio.get_running_loop().time() + self.connect_timeout
            while True:  # a cold container takes a while: retry until it answers
                try:
                    self._ws = await self._http.ws_connect(
                        self.url, headers={SECRET_HEADER: self.secret}, heartbeat=20, max_msg_size=0
                    )
                    break
                except aiohttp.WSServerHandshakeError as e:
                    if e.status in (401, 403):
                        raise SpeechError("The speech server rejected the secret (check SARAS_SPEECH_SECRET).") from e
                    err: Exception = e
                except (aiohttp.ClientError, OSError) as e:
                    err = e
                if asyncio.get_running_loop().time() > deadline:
                    raise SpeechError(f"Could not reach the speech server: {err}") from err
                log.info("speech server not ready yet (%s), retrying", _short(err))
                await asyncio.sleep(2)
            self._reader = asyncio.create_task(self._read(self._ws))
            return self._ws

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for msg in ws:
                if msg.type is aiohttp.WSMsgType.TEXT:
                    m = json.loads(msg.data)
                    q = self._queues.get(m.get("id"))
                    if q:
                        q.put_nowait(m)
        finally:
            for q in self._queues.values():  # connection lost: wake everyone up
                q.put_nowait({"type": "error", "message": "connection to the speech server was lost"})

    async def _request(self, payload: dict) -> tuple[int, asyncio.Queue]:
        ws = await self._connect()
        self._next_id += 1
        i = self._next_id
        q: asyncio.Queue = asyncio.Queue()
        self._queues[i] = q
        await ws.send_str(json.dumps({**payload, "id": i}))
        if self.on_activity:
            self.on_activity()
        return i, q

    async def _next(self, q: asyncio.Queue) -> dict:
        try:
            m = await asyncio.wait_for(q.get(), self.request_timeout)
        except TimeoutError:
            raise SpeechError("The speech server did not answer in time.") from None
        if m["type"] == "error":
            raise SpeechError(m.get("message", "speech server error"))
        return m

    async def transcribe(self, pcm: bytes) -> Transcription:
        msg = {"type": "transcribe", "audio": b64(pcm)}
        if self.languages:
            msg["languages"] = list(self.languages)
        if self.prompt:
            msg["prompt"] = self.prompt
        i, q = await self._request(msg)
        try:
            m = await self._next(q)
            return Transcription(m["text"], m["language"])
        finally:
            self._queues.pop(i, None)

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        i, q = await self._request({"type": "speak", "text": text})
        finished = False
        try:
            while True:
                m = await self._next(q)
                if m["type"] == "done":
                    finished = True
                    return
                yield base64.b64decode(m["audio"])
        finally:
            self._queues.pop(i, None)
            if not finished and self._ws is not None and not self._ws.closed:  # stopped early: free the GPU
                with suppress(Exception):
                    await self._ws.send_str(json.dumps({"type": "cancel", "id": i}))

    async def close(self) -> None:
        if self._ws is not None:
            with suppress(Exception):
                await self._ws.close()
        if self._reader:
            self._reader.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._reader
        if self._http:
            await self._http.close()
