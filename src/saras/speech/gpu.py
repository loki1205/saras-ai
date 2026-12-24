"""`saras warm` / `cool` / `usage`: start and stop the Modal GPU container, guarded by the budget."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass

from ..logs import log, redact
from ..settings import ConfigError, Settings
from .budget import UsageLog

APP_NAME = "saras-speech"
APP_MODULE = "saras.speech.modal_app"
_URL = re.compile(r"https://[\w.-]+\.modal\.run")


class ModalError(RuntimeError):
    pass


class StaleVersion(ModalError):
    """An older copy of the speech app is still running and answering instead of the new one."""


@dataclass
class CliResult:
    code: int
    output: str


def run_modal_cli(args: list[str], env: dict[str, str]) -> CliResult:
    """Run the `modal` command line. Replaced by a fake in tests."""
    try:
        # A wide "terminal", so Modal never wraps the app's long URL across lines (it did in GitHub Codespaces).
        p = subprocess.run([sys.executable, "-m", "modal", *args], env={**os.environ, "COLUMNS": "500", **env},
                           stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=1800)
    except FileNotFoundError as e:  # pragma: no cover
        raise ModalError("Python could not start Modal.") from e
    return CliResult(p.returncode, (p.stdout or "") + (p.stderr or ""))


def modal_env(s: Settings) -> dict[str, str]:
    env = {"SARAS_GPU": s.gpu, "SARAS_GPU_IDLE_SECONDS": str(s.gpu_idle_seconds),
           "SARAS_SPEECH_SECRET": s.speech_secret, "SARAS_VOICE_VOLUME": s.voice_volume,
           "SARAS_WHISPER_MODEL": s.whisper_model, "SARAS_WHISPER_BEAM": str(s.whisper_beam)}
    if s.modal_token_id and s.modal_token_secret:
        env.update(MODAL_TOKEN_ID=s.modal_token_id, MODAL_TOKEN_SECRET=s.modal_token_secret)
    return env


def speech_state_file(s: Settings):
    return s.state_dir / "speech.json"


def saved_url(s: Settings) -> str:
    """The websocket URL of the deployed app: from saras.toml, else the one `saras warm` saved."""
    if s.modal_url:
        return s.modal_url
    f = speech_state_file(s)
    if f.is_file():
        return json.loads(f.read_text(encoding="utf-8")).get("url", "")
    return ""


def ask_modal_for_url(s: Settings) -> str:
    """Ask Modal for the deployed app's web address (when the deploy output did not show it)."""
    code = ("import modal; print(modal.Cls.from_name('saras-speech', 'Speech')().web.get_web_url())")
    try:
        p = subprocess.run([sys.executable, "-c", code], env={**os.environ, **modal_env(s)}, capture_output=True,
                           text=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    m = _URL.findall(p.stdout or "")
    return to_ws_url(m[-1]) if m else ""


def to_ws_url(url: str) -> str:
    return re.sub(r"^http", "ws", url.rstrip("/"), count=1) + "/ws"


async def warm(
    s: Settings,
    cli: Callable[[list[str], dict[str, str]], CliResult] = run_modal_cli,
    wait_ready: Callable[[str], object] | None = None,
) -> str:
    """Deploy (a no-op when unchanged) and start the container. Refuses when over budget."""
    if not s.speech_secret:
        raise ConfigError("SARAS_SPEECH_SECRET is not set. Put a long random string in .env (see docs/speech.md).")
    usage = UsageLog.for_settings(s)
    usage.check()  # raises BudgetExceeded before anything is started
    res = await asyncio.to_thread(cli, ["deploy", "-m", APP_MODULE], modal_env(s))
    if res.code != 0:
        raise ModalError("modal deploy failed:\n" + redact(res.output.strip()[-1500:], s.secrets))
    m = _URL.findall(res.output)
    url = to_ws_url(m[-1]) if m else (saved_url(s) or await asyncio.to_thread(ask_modal_for_url, s))
    if not url:
        raise ModalError("Deployed, but could not find the app's URL in Modal's output. Set [speech] modal_url.")
    speech_state_file(s).parent.mkdir(parents=True, exist_ok=True)
    speech_state_file(s).write_text(json.dumps({"url": url}), encoding="utf-8")
    usage.start()
    log.info("GPU container starting (%s)", s.gpu)
    try:
        try:
            await _wait(s, url, wait_ready)
        except StaleVersion:
            # Stopping the app ends the old container; deploying again starts the new version.
            log.info("an older version of the speech app is still running: stopping it and starting the new one")
            await cool(s, cli)
            res = await asyncio.to_thread(cli, ["deploy", "-m", APP_MODULE], modal_env(s))
            if res.code != 0:
                raise ModalError("modal deploy failed:\n" + redact(res.output.strip()[-1500:], s.secrets))
            UsageLog.for_settings(s).start()
            await _wait(s, url, wait_ready)
    except ModalError:
        log.info("stopping the GPU container so it does not keep billing")
        try:
            await cool(s, cli)
        except Exception:  # pragma: no cover - the original error matters more
            pass
        raise
    usage.activity()
    return url


def expected_version() -> str:
    """PROTOCOL_NOTE of the speech app in this checkout (read from the source: importing it needs Modal)."""
    from pathlib import Path

    src = (Path(__file__).parent / "modal_app.py").read_text(encoding="utf-8")
    m = re.search(r'^PROTOCOL_NOTE = "([^"]+)"', src, re.M)
    return m.group(1) if m else ""


def health_url(ws_url: str) -> str:
    return re.sub(r"/ws$", "", re.sub(r"^ws", "http", ws_url, count=1)) + "/health"


async def check_health(s: Settings, ws_url: str, timeout: float = 900, get=None) -> None:
    """Wait for GET /health on the speech app. Raises ModalError with the app's own error if loading failed.

    Plain HTTP, so a failure comes back in words rather than as a bare "HTTP 500" on the websocket.
    `get(url, headers)` returns (status, text); replaced in tests.
    """
    from .protocol import SECRET_HEADER

    get = get or _http_get
    url = health_url(ws_url)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    log.info("waiting for the GPU container at %s to load the models (2-5 minutes on a cold start)", url)
    while True:
        try:
            status, text = await get(url, {SECRET_HEADER: s.speech_secret})
        except Exception as e:  # network hiccup, or the container is still starting
            status, text = 0, f"{type(e).__name__}: {e}"
        if status == 200:
            body = json.loads(text)
            if expected_version() and body.get("version") and body["version"] != expected_version():
                raise StaleVersion(f"the running speech app is {body.get('version')}, not {expected_version()}")
            if body.get("ready"):
                log.info("models loaded (%s)", body.get("version", "?"))
                return
            raise ModalError("The speech app started, but loading the models failed:\n"
                             + redact(str(body.get("error") or "unknown error"), s.secrets)
                             + "\n\nThe GPU container has been stopped. Paste the lines above to get it fixed.")
        if status == 401:
            raise ModalError("The speech app refused Saras's secret. Run `saras warm` again so Modal gets the "
                             "SARAS_SPEECH_SECRET from your .env.")
        if loop.time() > deadline:
            raise ModalError(f"The speech app did not become ready in {int(timeout)} s (last answer: HTTP {status}: "
                             f"{redact(text[:300], s.secrets)}). Run `saras cool`, then try again.")
        if (status == 404 and "Not Found" in text) or status == 422:
            # Our own app answered, but a version without /health: an old container is still running.
            raise StaleVersion("an older version of the speech app is still running")
        if status == 404:
            log.info("speech app answered HTTP 404 at %s: %s", url, text[:150].strip())
        else:
            log.info("speech app not ready yet (%s), retrying", f"HTTP {status}: {text[:150]}" if status else text[:150])
        await asyncio.sleep(5)


async def _http_get(url: str, headers: dict[str, str]) -> tuple[int, str]:
    import aiohttp

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as http:
        async with http.get(url, headers=headers) as r:
            return r.status, await r.text()


async def _wait(s: Settings, url: str, wait_ready) -> None:
    if wait_ready is not None:
        await wait_ready(url)
    else:
        await _wait_ready(s, url)


async def _wait_ready(s: Settings, url: str) -> None:
    from .client import ModalSpeechService

    await check_health(s, url)
    svc = ModalSpeechService(url, s.speech_secret, connect_timeout=600)
    try:
        await svc._connect()
    finally:
        await svc.close()


async def cool(s: Settings, cli: Callable[[list[str], dict[str, str]], CliResult] = run_modal_cli) -> None:
    """Stop the container at once."""
    res = await asyncio.to_thread(cli, ["app", "stop", APP_NAME, "--yes"], modal_env(s))
    UsageLog.for_settings(s).end()  # record the end even if Modal says it was already stopped
    if res.code != 0 and "not found" not in res.output.lower():
        raise ModalError("modal app stop failed:\n" + redact(res.output.strip()[-1500:], s.secrets))


def format_usage(s: Settings) -> str:
    u = UsageLog.for_settings(s).month_usage()
    return (f"{u.month}: {u.sessions} GPU session(s), {u.hours:.2f} h, estimated ${u.estimated_usd:.2f} "
            f"of ${u.limit_usd:.2f} limit ({s.gpu} at ${s.gpu_hourly_usd:.2f}/h). "
            "An estimate from Saras's own records, not Modal's bill: check modal.com/settings/usage.")
