"""Keep the computer awake while a meeting is due within 10 minutes or under way, and let it sleep otherwise."""

from __future__ import annotations

import subprocess
from collections.abc import Callable

from ..logs import log

ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
LEAD_SECONDS = 600


def _win_set(flags: int) -> int:  # pragma: no cover - Windows only
    import ctypes

    return ctypes.windll.kernel32.SetThreadExecutionState(flags)


def inhibit_command(os_name: str) -> list[str] | None:
    if os_name == "linux":
        return ["systemd-inhibit", "--what=sleep:idle", "--who=Saras", "--why=A meeting is due or under way", "--mode=block", "sleep", "infinity"]
    if os_name == "mac":
        return ["caffeinate", "-dimsu"]
    return None


def tool_available(os_name: str, which: Callable[[str], str | None]) -> bool:
    """Whether this computer has what keep-awake needs."""
    if os_name == "windows":
        return True  # SetThreadExecutionState is part of Windows
    cmd = inhibit_command(os_name)
    return bool(cmd and which(cmd[0]))


class KeepAwake:
    """`hold()` stops sleep, `release()` allows it again. Both are safe to call any number of times."""

    def __init__(self, os_name: str, spawn: Callable = subprocess.Popen, win_set: Callable[[int], int] = _win_set):
        self.os, self._spawn, self._win_set = os_name, spawn, win_set
        self._proc = None
        self.held = False

    def hold(self) -> bool:
        if self.held:
            return True
        try:
            if self.os == "windows":
                self._win_set(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)  # must be released from this same thread
            else:
                cmd = inhibit_command(self.os)
                if cmd is None:
                    return False
                self._proc = self._spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, AttributeError) as e:
            log.warning("could not keep the computer awake (%s); it may sleep during the meeting", type(e).__name__)
            return False
        self.held = True
        log.info("keeping the computer awake: a meeting is due or under way")
        return True

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        try:
            if self.os == "windows":
                self._win_set(ES_CONTINUOUS)
            elif self._proc is not None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5)
                except Exception:
                    self._proc.kill()
        except (OSError, AttributeError):
            pass
        self._proc = None
        log.info("the computer may sleep again")


def meeting_due(meetings, now: float, lead: float = LEAD_SECONDS) -> bool:
    """True when a scheduled meeting starts within `lead` seconds (or has started and not ended), or one is running."""
    for m in meetings:
        if m.state == "running":
            return True
        if m.state == "scheduled" and m.start - lead <= now < m.end:
            return True
    return False


def make_keep_awake() -> KeepAwake:
    from .probes import os_name

    return KeepAwake(os_name())


__all__ = ["KeepAwake", "meeting_due", "tool_available", "make_keep_awake", "inhibit_command"]
