"""The websocket protocol between Saras (laptop) and the Modal speech app.

One websocket per meeting, authenticated with a shared secret in the `X-Saras-Secret` header
(`Authorization: Bearer <secret>` is also accepted, but Modal's proxy uses that header for its own tokens).
All messages are JSON text; audio is base64 16-bit mono PCM at 16 kHz.

  client -> server  {"type":"transcribe","id":N,"audio":b64[,"languages":["en","hi"],"prompt":"..."]}
                    {"type":"speak","id":N,"text":"..."}
                    {"type":"cancel","id":N}
  server -> client  {"type":"transcript","id":N,"text":"...","language":"en"}
                    {"type":"audio","id":N,"audio":b64}        (one per sentence, as soon as ready)
                    {"type":"done","id":N}
                    {"type":"error","id":N,"message":"..."}

`serve()` is the server side, independent of the web framework: the Modal app and the tests
both drive it with a receive and a send function.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
from collections.abc import Awaitable, Callable

from .types import SpeechService


SECRET_HEADER = "X-Saras-Secret"


def check_secret(header: str | None, secret: str) -> bool:
    """`header` is the X-Saras-Secret value, or an `Authorization: Bearer <secret>` value."""
    if not secret or not header:
        return False
    given = header[len("Bearer "):] if header.startswith("Bearer ") else header
    return bool(given) and hmac.compare_digest(given, secret)


def why_refused(headers, secret: str) -> str:
    """A reason for the server log that never reveals the secret."""
    if not secret:
        return "the server has no SARAS_SPEECH_SECRET (redeploy with `saras warm`)"
    if not headers.get(SECRET_HEADER.lower()) and not headers.get("authorization"):
        return "the request carried no secret header (a proxy may have removed it)"
    return "the secret does not match (redeploy with `saras warm` after changing it)"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


async def serve(
    receive: Callable[[], Awaitable[str | None]],
    send: Callable[[str], Awaitable[None]],
    service: SpeechService,
    on_activity: Callable[[], None] | None = None,
) -> None:
    """Handle one connection until `receive` returns None (closed)."""
    jobs: dict[int, asyncio.Task] = {}
    send_lock = asyncio.Lock()

    async def reply(**msg) -> None:
        async with send_lock:
            await send(json.dumps(msg))

    async def do_transcribe(i: int, audio: bytes, hints: dict) -> None:
        try:
            t = await (service.transcribe(audio, **hints) if hints else service.transcribe(audio))
            await reply(type="transcript", id=i, text=t.text, language=t.language)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # report, keep the connection alive
            await reply(type="error", id=i, message=f"{type(e).__name__}: {e}")

    async def do_speak(i: int, text: str) -> None:
        try:
            async for chunk in service.speak(text):
                await reply(type="audio", id=i, audio=b64(chunk))
                if on_activity:
                    on_activity()
            await reply(type="done", id=i)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await reply(type="error", id=i, message=f"{type(e).__name__}: {e}")

    try:
        while (raw := await receive()) is not None:
            if on_activity:
                on_activity()
            try:
                msg = json.loads(raw)
                kind, i = msg["type"], int(msg.get("id", 0))
            except (ValueError, KeyError, TypeError):
                await reply(type="error", id=0, message="bad message")
                continue
            if kind == "transcribe":
                hints = {k: msg[k] for k in ("languages", "prompt") if msg.get(k)}
                jobs[i] = asyncio.create_task(do_transcribe(i, base64.b64decode(msg["audio"]), hints))
            elif kind == "speak":
                jobs[i] = asyncio.create_task(do_speak(i, msg["text"]))
            elif kind == "cancel":
                if job := jobs.pop(i, None):
                    job.cancel()
            else:
                await reply(type="error", id=i, message=f"unknown message type {kind!r}")
            for k in [k for k, j in jobs.items() if j.done()]:
                del jobs[k]
    finally:
        for j in jobs.values():
            j.cancel()
        await asyncio.gather(*jobs.values(), return_exceptions=True)
