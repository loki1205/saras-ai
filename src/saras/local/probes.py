"""Everything doctor and the wizard touch outside Saras: commands, HTTP, SMTP, the disk.

One small class so tests can replace it with a fake and never leave the machine."""

from __future__ import annotations

import asyncio
import os
import platform as _platform
import shutil
import smtplib

# Named outright: otherwise smtplib looks up this computer's full network name before every
# connection, which can stall for many seconds on macOS. Mail servers accept any name here.
EHLO_NAME = "localhost"
import ssl
import subprocess
import sys
from dataclasses import dataclass

import aiohttp

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GITHUB_BASE = "https://api.github.com"
MODAL_BASE = "https://api.modal.com"


class ProbeError(Exception):
    """The service could not be reached at all (as opposed to answering with an error)."""


@dataclass
class HttpAnswer:
    status: int
    body: object = None


def os_name() -> str:
    return {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")


class Probes:
    def __init__(self):
        self.os = os_name()
        self.machine = _platform.machine().lower()
        self.gemini_base = os.environ.get("SARAS_GEMINI_BASE_URL", GEMINI_BASE).rstrip("/")  # tests only
        self.github_base = os.environ.get("SARAS_GITHUB_API_URL", GITHUB_BASE).rstrip("/")  # tests only

    def which(self, cmd: str) -> str | None:
        return shutil.which(cmd)

    def has_module(self, name: str) -> bool:
        import importlib.util

        return importlib.util.find_spec(name) is not None

    def run(self, args: list[str], timeout: float = 30) -> tuple[int, str]:
        try:
            p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError:
            return 127, f"{args[0]}: not found"
        except subprocess.TimeoutExpired:
            return 124, "timed out"
        return p.returncode, (p.stdout or "") + (p.stderr or "")

    async def http_get(self, url: str, headers: dict | None = None, timeout: float = 15) -> HttpAnswer:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
                async with s.get(url, headers=headers or {}) as r:
                    try:
                        body = await r.json(content_type=None)
                    except (ValueError, aiohttp.ClientError):
                        body = None
                    return HttpAnswer(r.status, body)
        except (aiohttp.ClientError, TimeoutError, OSError) as e:
            raise ProbeError(type(e).__name__) from None

    async def smtp_login(self, host: str, port: int, user: str, password: str) -> None:
        """Log in without sending anything. Raises ProbeError(reason)."""
        def go():
            try:
                if port == 465:
                    smtp = smtplib.SMTP_SSL(host, port, local_hostname=EHLO_NAME, timeout=20, context=ssl.create_default_context())
                else:
                    smtp = smtplib.SMTP(host, port, local_hostname=EHLO_NAME, timeout=20)
                with smtp:
                    if port == 587:
                        smtp.starttls(context=ssl.create_default_context())
                    smtp.login(user, password)
            except smtplib.SMTPAuthenticationError:
                raise ProbeError("the password was refused") from None
            except (smtplib.SMTPException, OSError) as e:
                raise ProbeError(f"could not connect ({type(e).__name__})") from None
        await asyncio.to_thread(go)

    def disk_free_gb(self, path) -> float:
        p = path
        while not p.exists() and p.parent != p:
            p = p.parent
        return shutil.disk_usage(p).free / 1e9
