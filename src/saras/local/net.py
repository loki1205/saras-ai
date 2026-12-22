"""Which address Saras's audio server listens on. Never the network: only this computer (or Docker's private bridge)."""

from __future__ import annotations

import subprocess
import sys

LOCAL = "127.0.0.1"
ANY = ("0.0.0.0", "::", "")


def _docker_bridge_ip() -> str:
    """The address of Docker's private `docker0` bridge on native Linux (the bot reaches the host through it)."""
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "docker0"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    for part in out.split():
        if "/" in part and part[0].isdigit():
            return part.split("/")[0]
    return ""


def resolve_bind_host(configured: str, platform: str = sys.platform, bridge_ip=_docker_bridge_ip) -> str:
    """`auto` means 127.0.0.1, except on native Linux where Docker containers reach the host through the docker0 bridge
    (a private interface that is not reachable from the network). Docker Desktop (Windows, macOS, WSL) forwards to 127.0.0.1."""
    if configured in ("", "auto"):
        if platform.startswith("linux"):
            return bridge_ip() or LOCAL
        return LOCAL
    return configured


def is_exposed(host: str) -> bool:
    """True when `host` would accept connections from other computers."""
    return host in ANY
