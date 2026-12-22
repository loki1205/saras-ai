"""The CI job that follows the README quick start on a clean runner, after ./setup.sh, up to `saras doctor`.

Run it with the virtual environment's Python from the repo root:  python -m tests.quickstart_ci

Gemini, GitHub, Attendee and Gmail are fakes on localhost; `saras init` is driven through its real prompts (answers on stdin), then
`saras doctor` must show those services green and every service we did not fake as a problem with a fix."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp import web

from saras.work.config_edit import set_value
from tests.fake_smtp import FakeSMTP

ATTENDEE_KEY, GEMINI_KEY, GITHUB_TOKEN, GMAIL_PASSWORD = "att-key-1", "gem-key-1", "ghp-token-1", "app-password-123"


def fake_services() -> web.Application:
    async def bots(req):
        return web.json_response({"results": []}) if req.headers.get("Authorization") == f"Token {ATTENDEE_KEY}" else web.Response(status=401)

    async def models(req):
        return web.json_response({"models": []}) if req.headers.get("x-goog-api-key") == GEMINI_KEY else web.json_response({"error": {}}, status=400)

    async def user(req):
        return web.json_response({"login": "ada-e"}) if req.headers.get("Authorization") == f"Bearer {GITHUB_TOKEN}" else web.Response(status=401)

    async def repo(req):
        return web.json_response({"full_name": req.match_info["owner"] + "/" + req.match_info["name"]})

    app = web.Application()
    app.router.add_get("/api/v1/bots", bots)
    app.router.add_get("/v1beta/models", models)
    app.router.add_get("/user", user)
    app.router.add_get("/repos/{owner}/{name}", repo)
    return app


async def run(cmd: list[str], env: dict, stdin: str = "") -> tuple[int, str]:
    p = await asyncio.create_subprocess_exec(*cmd, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT)
    out, _ = await p.communicate(stdin.encode())
    return p.returncode, out.decode(errors="replace")


async def main() -> int:
    runner = web.AppRunner(fake_services())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    smtp = FakeSMTP(password=GMAIL_PASSWORD)
    await smtp.start()
    state = tempfile.mkdtemp(prefix="saras-ci-")
    base = f"http://127.0.0.1:{port}"
    set_value(Path("saras.toml"), "attendee", "base_url", base)
    set_value(Path("saras.toml"), "briefing", "smtp_host", "127.0.0.1")
    set_value(Path("saras.toml"), "briefing", "smtp_port", smtp.port)
    env = {**os.environ, "SARAS_STATE_DIR": state, "SARAS_GEMINI_BASE_URL": f"{base}/v1beta", "SARAS_GITHUB_API_URL": base,
           "PYTHONIOENCODING": "utf-8"}
    for k in ("GEMINI_API_KEY", "ATTENDEE_API_KEY", "SARAS_GITHUB_TOKEN", "GMAIL_APP_PASSWORD", "GMAIL_ADDRESS"):
        env.pop(k, None)
    saras = [sys.executable, "-m", "saras.cli"]
    answers = "\n".join([
        "Ada Example", "Ada, Ada E", "ada@example.com", "Europe/Oslo",  # you
        ATTENDEE_KEY,                                                    # attendee
        "",                                                              # google: skipped, needs a browser
        "saras@example.com", GMAIL_PASSWORD,                             # gmail
        GEMINI_KEY,                                                      # gemini
        "",                                                              # modal: skipped
        GITHUB_TOKEN, "acme/api",                                        # github
        "",                                                              # voice: skipped
        "n",                                                             # service: not on a CI runner
    ]) + "\n"
    code, out = await run(saras + ["init"], env, answers)
    print(out)
    if code != 0:
        print("saras init failed")
        return 1
    code, out = await run(saras + ["init", "--list"], env)
    print(out)
    for key in ("you", "attendee", "gmail", "gemini", "github"):
        if not any(line.startswith(key) and "done" in line for line in out.splitlines()):
            print(f"step {key} should be done")
            return 1
    code, out = await run(saras + ["doctor"], env)
    print(out)
    problems = []
    for name in ("Your details", "Attendee", "Gemini", "Gmail", "GitHub", "Disk space", "Nothing listens beyond this computer"):
        if not any(line.startswith("[ ok ] " + name) for line in out.splitlines()):
            problems.append(f"{name} should be green")
    for name in ("Modal", "Voice sample", "Saras's Google sign-in"):
        lines = out.splitlines()
        i = next((i for i, line in enumerate(lines) if line.startswith("[FAIL] " + name)), None)
        if i is None or "fix:" not in lines[i + 1]:
            problems.append(f"{name} should fail with a fix")
    if code != 1:
        problems.append("doctor should exit 1 while some services are not set up")
    if len(smtp.logins) < 1:
        problems.append("the Gmail check never logged in")
    await smtp.stop()
    await runner.cleanup()
    print("\n".join(problems) or "quick start OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
