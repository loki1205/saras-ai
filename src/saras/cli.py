"""The `saras` command line."""

from __future__ import annotations

import argparse
import asyncio
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .control import ControlServer, NoCurrentCall, call_control
from .logs import setup_logging
from .meet import GoogleMeetAdapter
from .session import CallSession, format_caption
from .settings import ConfigError, Settings, load_settings
from .testcall import run_test_call
from .speech import gpu
from .speech.budget import BudgetExceeded
from .speech.client import SpeechError
from .brain.llm import LLMError
from .speech.voice import ModalVolumeStore, VoiceSampleError, set_voice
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

    sub.add_parser("warm", help="start the speech GPU on Modal (about 3 minutes before a meeting)")
    sub.add_parser("cool", help="stop the speech GPU at once")
    sub.add_parser("usage", help="show this month's estimated GPU spend")

    v = sub.add_parser("voice", help="set up and test your cloned voice")
    vsub = v.add_subparsers(dest="voice_command", required=True)
    vs = vsub.add_parser("set", help="check a recording of your voice and upload it to the private Modal volume")
    vs.add_argument("file", type=Path)
    vt = vsub.add_parser("test", help="speak some text in your cloned voice and play it here")
    vt.add_argument("text")
    vt.add_argument("--local", action="store_true", help="laptop mode: Kokoro's generic voice, no Modal")
    vt.add_argument("--out", type=Path, help="where to write the WAV (default: a temporary file)")

    e = sub.add_parser("echo-call", help="join, print what each speaker says, repeat on 'Saras, repeat that'")
    e.add_argument("url")
    e.add_argument("--guest", action="store_true")
    e.add_argument("--local", action="store_true", help="laptop mode: faster-whisper small + Kokoro, no Modal")

    a = sub.add_parser("attend", help="join and take part in the meeting: give the update, answer, defer")
    a.add_argument("url")
    a.add_argument("--guest", action="store_true")
    a.add_argument("--update", type=Path, default=Path("update.md"), help="the update to give (default: update.md)")
    a.add_argument("--notes", type=Path, default=Path("notes.md"), help="notes and wishes for this meeting (default: notes.md)")
    a.add_argument("--local", action="store_true", help="laptop mode: faster-whisper small + Kokoro, no Modal")
    return p


def make_speech(settings: Settings, local: bool):
    """The SpeechService to use: laptop models with --local, otherwise the Modal app."""
    if local:
        from .speech.local import LocalSpeechService

        return LocalSpeechService()
    from .speech.budget import UsageLog
    from .speech.client import ModalSpeechService

    usage = UsageLog.for_settings(settings)
    return ModalSpeechService(gpu.saved_url(settings), settings.speech_secret, on_activity=usage.activity)


async def _echo_call(settings: Settings, args) -> int:
    from .speech.echo import run_echo_call

    speech = make_speech(settings, args.local)
    adapter = GoogleMeetAdapter(settings)
    mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
    try:
        await run_echo_call(settings, adapter, speech, args.url, mode)
    finally:
        await adapter.client.close()
    return 0


async def _attend(settings: Settings, args) -> int:
    from .brain.attend import Attend, read_text
    from .brain.llm import GeminiLLM

    if not args.update.is_file():
        print(f"saras: no update at {args.update}; Saras will have nothing to report (write one, or pass --update).", file=sys.stderr)
    llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model)
    adapter = GoogleMeetAdapter(settings)
    mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
    loop = asyncio.get_running_loop()
    attend = Attend(adapter, make_speech(settings, args.local), llm, settings,
                    read_text(args.update), read_text(args.notes))
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, lambda: asyncio.ensure_future(attend.session.close("interrupted")))
    try:
        record = await attend.run(args.url, mode)
    finally:
        await adapter.client.close()
    lat = sorted(x.latency_s for x in record.said if x.latency_s is not None)
    print(f"Left: {record.end_reason}. Saras spoke {len(record.said)} times, deferred {len(record.deferred)}, "
          f"was interrupted {record.interruptions} times. Cost ~${record.cost.get('usd', 0):.4f}"
          + (f", median reply latency {lat[len(lat) // 2]:.2f}s" if lat else "") + f".\nRecord: {attend.record_path}")
    return 1 if attend.session.failure else 0


async def _voice_test(settings: Settings, args) -> int:
    from .speech.playback import play_wav
    from .wav import write_wav

    speech = make_speech(settings, args.local)
    try:
        pcm = b"".join([c async for c in speech.speak(args.text)])
    finally:
        await speech.close()
    out = args.out or Path(tempfile.mkdtemp(prefix="saras-voice-")) / "test.wav"
    write_wav(out, pcm)
    print(f"Wrote {out}")
    if not play_wav(out):
        print("No audio player found (afplay, ffplay or aplay); open the file yourself.")
    return 0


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
        if args.command == "usage":
            print(gpu.format_usage(settings))
            return 0
        if args.command == "cool":
            asyncio.run(gpu.cool(settings))
            print("GPU container stopped.")
            return 0
        if args.command == "warm":
            url = asyncio.run(gpu.warm(settings))
            print(f"GPU is warm ({settings.gpu}). It scales to zero {settings.gpu_idle_seconds // 60} minutes after the last request, or run `saras cool`.\n{gpu.format_usage(settings)}")
            return 0
        if args.command == "voice":
            if args.voice_command == "set":
                r = set_voice(args.file, ModalVolumeStore(settings))
                print(f"Voice sample accepted ({r.seconds:.0f}s, {r.rms_dbfs:.0f} dBFS) and stored in the private Modal volume '{settings.voice_volume}'.")
                return 0
            return asyncio.run(_voice_test(settings, args))
        if args.command == "leave":
            asyncio.run(call_control(settings, "POST", "/leave"))
            print("Leaving the call.")
            return 0
        settings.require_api_key()
        if args.command == "attend":
            return asyncio.run(_attend(settings, args))
        if args.command == "echo-call":
            return asyncio.run(_echo_call(settings, args))
        mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
        if args.command == "join":
            return asyncio.run(_join(settings, args.url, mode))
        if args.command == "test-call":
            return asyncio.run(_test_call(settings, args))
    except (ConfigError, NoCurrentCall, BudgetExceeded, SpeechError, LLMError, VoiceSampleError, gpu.ModalError, ValueError, RuntimeError, TimeoutError) as e:
        print(f"saras: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
