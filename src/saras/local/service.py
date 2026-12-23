"""`saras service install | uninstall | status`: start `saras daemon` when the owner logs in.

Windows: Task Scheduler. Linux: a systemd user service. macOS: a launchd agent. Nothing needs administrator rights."""

from __future__ import annotations

import plistlib
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from ..settings import ConfigError

NAME = "Saras"
UNIT = "saras.service"
LABEL = "dev.saras.daemon"

Run = Callable[[list[str]], tuple[int, str]]


@dataclass
class ServiceStatus:
    installed: bool
    running: bool
    detail: str = ""


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"' if any(c in s for c in " \t\"'") else s


class ServiceManager:
    def __init__(self, os_name: str, project_dir: Path, config_path: Path, run: Run, home: Path | None = None,
                 python: str | None = None, uid: int | None = None, log_file: Path | None = None):
        self.os, self.dir, self.config = os_name, Path(project_dir).resolve(), Path(config_path).resolve()
        self.run, self.home = run, Path(home) if home else Path.home()
        self.python = python or sys.executable
        self.uid = uid if uid is not None else (__import__("os").getuid() if hasattr(__import__("os"), "getuid") else 0)
        self.log_file = log_file or self.home / ".saras" / "daemon.log"

    # ---- what runs -----------------------------------------------------------------
    @property
    def args(self) -> list[str]:
        return [self.python, "-m", "saras.cli", "--config", str(self.config), "daemon"]

    @property
    def unit_path(self) -> Path:
        return self.home / ".config" / "systemd" / "user" / UNIT

    @property
    def plist_path(self) -> Path:
        return self.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"

    def unit_text(self) -> str:
        return ("[Unit]\nDescription=Saras, your AI stand-in for meetings\nAfter=network-online.target\n\n"
                f"[Service]\nType=simple\nWorkingDirectory={_quote(str(self.dir))}\n"
                f"ExecStart={' '.join(_quote(a) for a in self.args)}\nRestart=on-failure\nRestartSec=15\n\n"
                "[Install]\nWantedBy=default.target\n")

    def plist_bytes(self) -> bytes:
        return plistlib.dumps({"Label": LABEL, "ProgramArguments": self.args, "WorkingDirectory": str(self.dir),
                               "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
                               "StandardOutPath": str(self.log_file), "StandardErrorPath": str(self.log_file)})

    def task_xml(self) -> str:
        exe, rest = self.args[0], " ".join(_quote(a) if " " in a else a for a in self.args[1:])
        return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Saras, your AI stand-in for meetings. Starts when you log in.</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>5</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(exe)}</Command><Arguments>{escape(rest)}</Arguments><WorkingDirectory>{escape(str(self.dir))}</WorkingDirectory></Exec></Actions>
</Task>
"""

    # ---- commands ------------------------------------------------------------------
    def _must(self, args: list[str], what: str) -> str:
        code, out = self.run(args)
        if code != 0:
            raise ConfigError(f"Could not {what}: {out.strip()[-300:] or 'exit code ' + str(code)}")
        return out

    def install(self) -> str:
        if not self.config.is_file():
            raise ConfigError(f"No config at {self.config}. Run `saras init` first.")
        if self.os == "linux":
            self.unit_path.parent.mkdir(parents=True, exist_ok=True)
            self.unit_path.write_text(self.unit_text(), encoding="utf-8")
            self._must(["systemctl", "--user", "daemon-reload"], "reload systemd")
            self._must(["systemctl", "--user", "enable", "--now", UNIT], "start the service")
            return f"Installed {self.unit_path}. Saras starts when you log in and is running now."
        if self.os == "mac":
            self.plist_path.parent.mkdir(parents=True, exist_ok=True)
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            self.plist_path.write_bytes(self.plist_bytes())
            self.run(["launchctl", "bootout", f"gui/{self.uid}/{LABEL}"])  # a stale copy is replaced
            self._must(["launchctl", "bootstrap", f"gui/{self.uid}", str(self.plist_path)], "start the launchd agent")
            return f"Installed {self.plist_path}. Saras starts when you log in and is running now."
        if self.os == "windows":
            with tempfile.TemporaryDirectory() as d:
                xml = Path(d) / "saras-task.xml"
                xml.write_text(self.task_xml(), encoding="utf-16")
                self._must(["schtasks", "/Create", "/TN", NAME, "/XML", str(xml), "/F"], "create the scheduled task")
            self.run(["schtasks", "/Run", "/TN", NAME])
            return f"Created the scheduled task '{NAME}'. Saras starts when you log in and is running now."
        raise ConfigError(f"Starting on login is not supported on {self.os}.")

    def uninstall(self) -> str:
        if self.os == "linux":
            self.run(["systemctl", "--user", "disable", "--now", UNIT])  # stops the daemon, which leaves its meeting cleanly
            self.unit_path.unlink(missing_ok=True)
            self.run(["systemctl", "--user", "daemon-reload"])
        elif self.os == "mac":
            self.run(["launchctl", "bootout", f"gui/{self.uid}/{LABEL}"])
            self.plist_path.unlink(missing_ok=True)
        elif self.os == "windows":
            self.run(["schtasks", "/End", "/TN", NAME])
            self.run(["schtasks", "/Delete", "/TN", NAME, "/F"])
        else:
            raise ConfigError(f"Starting on login is not supported on {self.os}.")
        return "Saras no longer starts when you log in, and the running copy was stopped."

    def status(self) -> ServiceStatus:
        if self.os == "linux":
            if not self.unit_path.is_file():
                return ServiceStatus(False, False, "not installed")
            _, out = self.run(["systemctl", "--user", "is-active", UNIT])
            running = out.strip() == "active"
            return ServiceStatus(True, running, "running" if running else f"installed, but {out.strip() or 'not running'}")
        if self.os == "mac":
            if not self.plist_path.is_file():
                return ServiceStatus(False, False, "not installed")
            code, _ = self.run(["launchctl", "print", f"gui/{self.uid}/{LABEL}"])
            return ServiceStatus(True, code == 0, "running" if code == 0 else "installed, but not loaded")
        if self.os == "windows":
            code, out = self.run(["schtasks", "/Query", "/TN", NAME, "/FO", "LIST"])
            if code != 0:
                return ServiceStatus(False, False, "not installed")
            running = "running" in out.lower()
            return ServiceStatus(True, running, "running" if running else "installed, waiting for the next login")
        return ServiceStatus(False, False, f"not supported on {self.os}")
