"""The individual health checks. Each one returns a Result and says how to fix what is wrong.

The same service checks are used by `saras init` (to test a key as it is typed) and by `saras doctor`."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..settings import ConfigError, Settings
from ..speech.voice import voice_marker
from . import awake
from .net import is_exposed, resolve_bind_host
from .probes import Probes, ProbeError

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
PLACEHOLDER_NAMES = {"Your Name", ""}
PLACEHOLDER_EMAILS = {"you@example.com", ""}
HEARTBEAT_FRESH_S = 180
MIN_DISK_GB, WARN_DISK_GB = 2.0, 5.0


@dataclass
class Result:
    name: str
    status: str
    detail: str = ""
    fix: str = ""


@dataclass
class Ctx:
    settings: Settings
    probes: Probes
    now: Callable[[], float] = time.time
    config_path: Path = Path("saras.toml")
    project_dir: Path = Path(".")
    modal_cli: Callable | None = None  # (args, env) -> CliResult; tests replace it
    calendar_factory: Callable | None = None  # (settings) -> object with list_events/close
    service_status: Callable | None = None  # () -> ServiceStatus
    extra: dict = field(default_factory=dict)


def _r(name, status, detail="", fix=""):
    return Result(name, status, detail, fix)


# ---- the computer ----------------------------------------------------------------------


async def check_docker(c: Ctx) -> Result:
    if not c.probes.which("docker"):
        return _r("Docker", FAIL, "docker is not installed", "Install Docker Desktop (docker.com); on Windows turn on WSL2 when it asks.")
    code, out = c.probes.run(["docker", "info"], timeout=20)
    if code != 0:
        return _r("Docker", FAIL, "Docker is installed but not running", "Start Docker Desktop (or `sudo systemctl start docker` on Linux), then try again.")
    return _r("Docker", OK, "running")


async def check_ffmpeg(c: Ctx) -> Result:
    if c.probes.which("ffmpeg"):
        return _r("ffmpeg", OK)
    return _r("ffmpeg", FAIL, "not found", "Windows: winget install Gyan.FFmpeg (then open a new terminal). Linux: sudo apt install ffmpeg.")


async def check_owner(c: Ctx) -> Result:
    o = c.settings.owner
    problems = []
    if o.name in PLACEHOLDER_NAMES:
        problems.append("owner.name is still the example")
    if o.email in PLACEHOLDER_EMAILS:
        problems.append("owner.email is still the example")
    if problems:
        return _r("Your details", FAIL, "; ".join(problems), "Run `saras init` (or edit [owner] in saras.toml).")
    return _r("Your details", OK, f"{o.name}, briefings to {c.settings.briefing_recipient}")


async def check_localhost(c: Ctx) -> Result:
    host = resolve_bind_host(c.settings.realtime_host)
    if is_exposed(host):
        return _r("Nothing listens beyond this computer", FAIL, f"the audio server would listen on {host}, which other computers can reach",
                  "Remove `host` from [realtime] in saras.toml (the default only listens on this computer).")
    return _r("Nothing listens beyond this computer", OK, f"audio server on {host}, page on 127.0.0.1")


async def check_disk(c: Ctx) -> Result:
    free = c.probes.disk_free_gb(c.settings.state_dir)
    if free < MIN_DISK_GB:
        return _r("Disk space", FAIL, f"{free:.1f} GB free", "Free some space: meeting audio and the Docker images need a few GB.")
    if free < WARN_DISK_GB:
        return _r("Disk space", WARN, f"{free:.1f} GB free", "Getting low: free up a few GB.")
    return _r("Disk space", OK, f"{free:.0f} GB free")


async def check_platform(c: Ctx) -> Result:
    if c.probes.os == "mac" and ("arm" in c.probes.machine or "aarch" in c.probes.machine):
        return _r("Platform", WARN, "Apple Silicon: Attendee's Chrome bot is built for Intel/AMD and runs under emulation, which may be slow",
                  "It can work; if the bot joins late or audio stutters, use a Windows or Linux computer.")
    return _r("Platform", OK, c.probes.os)


# ---- services (also used by `saras init`) ------------------------------------------------


async def check_attendee(c: Ctx) -> Result:
    s = c.settings
    if not s.attendee_api_key:
        return _r("Attendee", FAIL, "ATTENDEE_API_KEY is not set",
                  "Run `saras attendee up`, open http://localhost:8000, create an API key and run `saras init` (docs/attendee.md).")
    try:
        a = await c.probes.http_get(f"{s.attendee_base_url}/api/v1/bots", {"Authorization": f"Token {s.attendee_api_key}"})
    except ProbeError:
        return _r("Attendee", FAIL, f"cannot reach {s.attendee_base_url}", "Start Docker, then run `saras attendee up`.")
    if a.status in (401, 403):
        return _r("Attendee", FAIL, "the API key was refused", "Create a new API key in Attendee (http://localhost:8000, Settings, API Keys) and run `saras init`.")
    if a.status >= 400:
        return _r("Attendee", FAIL, f"Attendee answered {a.status}", "Check `docker compose -f docker-compose.attendee.yml logs app`.")
    return _r("Attendee", OK, f"answering at {s.attendee_base_url}")


async def check_gemini(c: Ctx) -> Result:
    s = c.settings
    if not s.gemini_api_key:
        return _r("Gemini", FAIL, "GEMINI_API_KEY is not set", "Get a key at aistudio.google.com and run `saras init` (docs/accounts.md).")
    try:
        a = await c.probes.http_get(f"{c.probes.gemini_base}/models?pageSize=1", {"x-goog-api-key": s.gemini_api_key})
    except ProbeError:
        return _r("Gemini", FAIL, "cannot reach Google", "Check your internet connection.")
    if a.status in (400, 401, 403):
        return _r("Gemini", FAIL, "the key was refused", "Create a new key at aistudio.google.com and run `saras init`.")
    if a.status >= 400:
        return _r("Gemini", FAIL, f"Google answered {a.status}", "Try again in a minute.")
    return _r("Gemini", OK, f"key accepted (model {s.gemini_model}). Turn on billing for its project so meetings are not used for training")


async def check_gmail(c: Ctx) -> Result:
    s = c.settings
    missing = [n for n, v in (("GMAIL_ADDRESS", s.gmail_address), ("GMAIL_APP_PASSWORD", s.gmail_app_password)) if not v]
    if missing:
        return _r("Gmail", FAIL, f"{' and '.join(missing)} not set", "Make an app password for Saras's Gmail (docs/accounts.md) and run `saras init`.")
    if not s.briefing_recipient:
        return _r("Gmail", FAIL, "no address to send briefings to", "Set owner.email in saras.toml (`saras init`).")
    try:
        await c.probes.smtp_login(s.smtp_host, s.smtp_port, s.gmail_address, s.gmail_app_password)
    except ProbeError as e:
        return _r("Gmail", FAIL, str(e), "Use a Gmail *app password* (16 characters, 2-Step Verification on), not the normal password.")
    return _r("Gmail", OK, f"signed in as {s.gmail_address}; briefings go to {s.briefing_recipient}")


async def check_github(c: Ctx) -> Result:
    s = c.settings
    if not s.github_token:
        return _r("GitHub", FAIL, "SARAS_GITHUB_TOKEN is not set", "Create a read-only fine-grained token (docs/accounts.md) and run `saras init`.")
    h = {"Authorization": f"Bearer {s.github_token}", "Accept": "application/vnd.github+json", "User-Agent": "saras"}
    try:
        a = await c.probes.http_get(f"{c.probes.github_base}/user", h)
        if a.status in (401, 403):
            return _r("GitHub", FAIL, "the token was refused", "Create a new token (docs/accounts.md) and run `saras init`.")
        if a.status >= 400:
            return _r("GitHub", FAIL, f"GitHub answered {a.status}", "Try again in a minute.")
        login = (a.body or {}).get("login", "") if isinstance(a.body, dict) else ""
        if not s.github_repos:
            return _r("GitHub", WARN, f"token works{' for ' + login if login else ''}, but no repos are chosen", "Run `saras repos add owner/name`.")
        bad = []
        for repo in s.github_repos:
            r = await c.probes.http_get(f"{c.probes.github_base}/repos/{repo}", h)
            if r.status >= 400:
                bad.append(repo)
        if bad:
            return _r("GitHub", FAIL, f"the token cannot read {', '.join(bad)}", "Give the token access to those repos (and have an organisation approve it), or `saras repos remove` them.")
    except ProbeError:
        return _r("GitHub", FAIL, "cannot reach GitHub", "Check your internet connection.")
    return _r("GitHub", OK, f"token works{' for ' + login if login else ''}; reading {len(s.github_repos)} repo(s)")


async def check_modal(c: Ctx) -> Result:
    s = c.settings
    missing = [n for n, v in (("MODAL_TOKEN_ID", s.modal_token_id), ("MODAL_TOKEN_SECRET", s.modal_token_secret), ("SARAS_SPEECH_SECRET", s.speech_secret)) if not v]
    if missing:
        return _r("Modal", FAIL, f"{', '.join(missing)} not set", "Sign up at modal.com, run `modal token new`, and run `saras init` (docs/accounts.md).")
    if not c.probes.has_module("modal"):
        return _r("Modal", FAIL, "the modal package is not installed", 'Run: pip install -e ".[modal]"')
    from ..speech import gpu

    cli = c.modal_cli or gpu.run_modal_cli
    import asyncio

    try:
        res = await asyncio.to_thread(cli, ["token", "info"], gpu.modal_env(s))
    except gpu.ModalError as e:
        return _r("Modal", FAIL, str(e), "Reinstall with: pip install -e \".[modal]\"")
    if res.code != 0:
        return _r("Modal", FAIL, "Modal refused the token", "Run `modal token new` again and put the new id and secret in `saras init`.")
    from ..speech.budget import UsageLog

    u = UsageLog.for_settings(s).month_usage(c.now())
    detail = f"signed in. This month: about ${u.estimated_usd:.2f} of the ${u.limit_usd:.2f} limit"
    if u.over_limit:
        return _r("Modal", WARN, detail + " (limit reached: `saras warm` will refuse)", "Raise speech.monthly_limit_usd only if you are sure, and check modal.com/settings/usage.")
    if not gpu.saved_url(s):
        detail += "; the speech app is not deployed yet (`saras warm` does it)"
    return _r("Modal", OK, detail)


async def check_voice(c: Ctx) -> Result:
    if voice_marker(c.settings).is_file():
        return _r("Voice sample", OK, "uploaded")
    return _r("Voice sample", FAIL, "no voice sample has been uploaded", "Record 10 to 30 seconds of yourself and run `saras voice set my-voice.wav` (or use the Voice page).")


async def check_google(c: Ctx) -> Result:
    s = c.settings
    try:
        s.require_google_client()
    except ConfigError as e:
        return _r("Saras's Google sign-in", FAIL, str(e).split(" (see")[0], "Make a Google OAuth client file (docs/accounts.md) and run `saras init`.")
    if not s.google_token_file.is_file():
        return _r("Saras's Google sign-in", FAIL, "not signed in yet", "Run `saras calendar connect` and sign in as Saras's own Google account.")
    return _r("Saras's Google sign-in", OK, "signed in")


async def check_calendar(c: Ctx) -> Result:
    s = c.settings
    if not (s.google_client_file and s.google_token_file.is_file()):
        return _r("Calendar access", SKIP, "needs the Google sign-in first", "Fix 'Saras's Google sign-in' above.")
    from ..auto.gcal import CalendarError, GoogleCalendar

    api = (c.calendar_factory or GoogleCalendar)(s)
    try:
        now = c.now()
        events = await api.list_events(now, now + 3600)
    except (CalendarError, ConfigError) as e:
        return _r("Calendar access", FAIL, str(e), "Run `saras calendar connect` again; check the Calendar API is on in your Google Cloud project.")
    finally:
        await api.close()
    return _r("Calendar access", OK, f"read Saras's calendar ({len(events)} event(s) in the next hour)")


# ---- staying awake ---------------------------------------------------------------------


def heartbeat_file(settings: Settings) -> Path:
    return settings.state_dir / "daemon.json"


def write_heartbeat(settings: Settings, now: float) -> None:
    import os

    f = heartbeat_file(settings)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"ts": now, "pid": os.getpid()}), encoding="utf-8")


def read_heartbeat(settings: Settings) -> float:
    try:
        return float(json.loads(heartbeat_file(settings).read_text(encoding="utf-8"))["ts"])
    except (OSError, KeyError, ValueError):
        return 0.0


async def check_awake(c: Ctx) -> Result:
    if not awake.tool_available(c.probes.os, c.probes.which):
        tool = awake.inhibit_command(c.probes.os)[0]
        return _r("Staying awake", FAIL, f"`{tool}` is missing, so Saras cannot stop the computer sleeping in a meeting",
                  "Install systemd (Linux) or run on macOS/Windows." if c.probes.os == "linux" else f"Install {tool}.")
    running = c.now() - read_heartbeat(c.settings) < HEARTBEAT_FRESH_S
    svc = c.service_status() if c.service_status else None
    if running:
        tail = "" if svc is None or svc.installed else " (but it will not start again after you log out: `saras service install`)"
        return _r("Staying awake", OK, "Saras is running and holds the computer awake around meetings" + tail)
    if svc is not None and svc.installed:
        return _r("Staying awake", WARN, "Saras is not running right now; it starts at your next login", "Log out and in, or start it now: `saras daemon`.")
    return _r("Staying awake", WARN, "`saras daemon` is not running and does not start by itself",
              "Run `saras service install` so it starts when you log in. A sleeping or switched-off computer misses meetings.")


ALL = [check_owner, check_docker, check_ffmpeg, check_platform, check_attendee, check_google, check_calendar, check_modal,
       check_voice, check_gemini, check_gmail, check_github, check_disk, check_localhost, check_awake]
