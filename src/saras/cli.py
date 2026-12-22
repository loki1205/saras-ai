"""The `saras` command line."""

from __future__ import annotations

import argparse
import asyncio
import signal
import subprocess
import sys
from pathlib import Path

from .control import ControlServer, NoCurrentCall, call_control
from .logs import setup_logging
from .meet import GoogleMeetAdapter
from .session import CallSession, format_caption
from .settings import ConfigError, Settings, load_settings
from .testcall import run_test_call
from .types import JoinMode

COMPOSE_FILE = "docker-compose.attendee.yml"


def _compose(*args: str) -> int:
    return subprocess.call(["docker", "compose", "-f", COMPOSE_FILE, *args])


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="saras", description="An AI stand-in that joins your meetings.")
    p.add_argument("--config", help="path to saras.toml (default: ./saras.toml or $SARAS_CONFIG)")
    sub = p.add_subparsers(dest="command", required=True)

    att = sub.add_parser("attendee", help="manage the local Attendee stack")
    att.add_argument("action", choices=["up", "down"])

    j = sub.add_parser("join", help="join a Google Meet call and stream captions")
    j.add_argument("url")
    j.add_argument("--guest", action="store_true", help="join by name and wait to be admitted")

    s = sub.add_parser("say", help="play a WAV into the current call")
    s.add_argument("wav", type=Path)

    sub.add_parser("leave", help="leave the current call")

    t = sub.add_parser("test-call", help="join, record, play a WAV, leave")
    t.add_argument("url")
    t.add_argument("--guest", action="store_true")
    t.add_argument("--seconds", type=float, default=30, help="seconds of meeting audio to record")
    t.add_argument("--wav", type=Path, help="WAV to play into the call (default: a short beep)")
    t.add_argument("--out", type=Path, help="where to write the recording")
    return p


async def _join(settings: Settings, url: str, mode: JoinMode) -> int:
    adapter = GoogleMeetAdapter(settings)
    session = CallSession(adapter, settings, on_caption=lambda c: print(format_caption(c), flush=True))
    control = ControlServer(session, settings)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, lambda: asyncio.ensure_future(session.close("interrupted")))
    try:
        await session.start(url, mode)
        await control.start(url, adapter.bot_id)
        print(f"Joining {url} as {settings.owner.bot_display_name} ({mode.value}). Ctrl-C or `saras leave` to leave.")
        reason = await session.wait_closed()
        print(f"Left: {reason}")
        return 1 if session.failure else 0
    finally:
        await control.stop()
        await adapter.client.close()


async def _test_call(settings: Settings, args) -> int:
    adapter = GoogleMeetAdapter(settings)
    mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
    try:
        res = await run_test_call(settings, adapter, args.url, mode, args.seconds, args.wav, args.out)
    finally:
        await adapter.client.close()
    print(f"Done: {res.recorded_seconds:.1f}s recorded, {res.captions} captions, played {res.spoke_seconds:.1f}s.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "attendee":
        return _compose("up", "-d") if args.action == "up" else _compose("down")
    try:
        settings = load_settings(args.config)
        setup_logging(settings.secrets)
        if args.command == "say":
            res = asyncio.run(call_control(settings, "POST", "/say", {"path": str(args.wav.resolve())}))
            print(f"Played {res['seconds']:.1f}s into the call.")
            return 0
        if args.command == "leave":
            asyncio.run(call_control(settings, "POST", "/leave"))
            print("Leaving the call.")
            return 0
        settings.require_api_key()
        mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
        if args.command == "join":
            return asyncio.run(_join(settings, args.url, mode))
        if args.command == "test-call":
            return asyncio.run(_test_call(settings, args))
    except (ConfigError, NoCurrentCall, ValueError, RuntimeError, TimeoutError) as e:
        print(f"saras: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
