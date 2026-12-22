"""A Probes that never leaves the machine: scripted commands, HTTP answers, SMTP and disk."""

from pathlib import Path

from saras.local.probes import HttpAnswer, ProbeError, Probes


class FakeProbes(Probes):
    def __init__(self, os="linux", machine="x86_64", tools=("docker", "ffmpeg", "systemd-inhibit", "caffeinate", "modal"), free_gb=50.0):
        super().__init__()
        self.os, self.machine, self.tools, self.free_gb = os, machine, set(tools), free_gb
        self.commands: dict[str, tuple[int, str]] = {"docker": (0, "ok")}
        self.http: dict[str, HttpAnswer | None] = {}  # url prefix -> answer; None = unreachable
        self.smtp_error = ""
        self.smtp_calls: list[tuple] = []
        self.ran: list[list[str]] = []
        self.requests: list[tuple[str, dict]] = []

    def has_module(self, name):
        return True

    def which(self, cmd):
        return f"/usr/bin/{cmd}" if cmd in self.tools else None

    def run(self, args, timeout=30):
        self.ran.append(list(args))
        return self.commands.get(args[0], (0, ""))

    async def http_get(self, url, headers=None, timeout=15):
        self.requests.append((url, dict(headers or {})))
        for prefix in sorted(self.http, key=len, reverse=True):
            if url.startswith(prefix):
                a = self.http[prefix]
                if a is None:
                    raise ProbeError("ClientConnectorError")
                return a
        raise ProbeError("ClientConnectorError")

    async def smtp_login(self, host, port, user, password):
        self.smtp_calls.append((host, port, user, password))
        if self.smtp_error:
            raise ProbeError(self.smtp_error)

    def disk_free_gb(self, path):
        return self.free_gb


def good_http(p: FakeProbes, attendee="http://localhost:8000"):
    p.http[f"{attendee}/api/v1/bots"] = HttpAnswer(200, {"results": []})
    p.http[p.gemini_base] = HttpAnswer(200, {"models": []})
    p.http[f"{p.github_base}/user"] = HttpAnswer(200, {"login": "ada-e"})
    p.http[f"{p.github_base}/repos/"] = HttpAnswer(200, {})
    return p
