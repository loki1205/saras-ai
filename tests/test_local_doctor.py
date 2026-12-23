import dataclasses
import json
import time

import pytest

from saras.local import checks
from saras.local.checks import FAIL, OK, SKIP, WARN, Ctx
from saras.local.doctor import exit_code, format_report, run_doctor
from saras.local.probes import HttpAnswer
from saras.local.service import ServiceStatus
from saras.speech.gpu import CliResult
from tests.fake_probes import FakeProbes, good_http

pytestmark = pytest.mark.asyncio


@pytest.fixture
def full(settings, tmp_path):
    client = tmp_path / "client.json"
    client.write_text("{}", encoding="utf-8")
    s = dataclasses.replace(
        settings, gemini_api_key="gem-KEY", github_token="ghp-TOKEN", github_repos=("acme/api",),
        gmail_address="saras@example.com", gmail_app_password="app-pass", modal_token_id="ak", modal_token_secret="as",
        speech_secret="sp", google_client_file=str(client), attendee_base_url="http://localhost:8000")
    s.state_dir.mkdir(parents=True)
    s.google_token_file.write_text("{}", encoding="utf-8")
    (s.state_dir / "voice.json").write_text("{}", encoding="utf-8")
    (s.state_dir / "speech.json").write_text(json.dumps({"url": "https://x.modal.run"}), encoding="utf-8")
    s2 = dataclasses.replace(s, owner=dataclasses.replace(s.owner))
    checks.write_heartbeat(s2, time.time())
    return s2


class Cal:
    def __init__(self, s):
        pass

    async def list_events(self, a, b):
        return [{}]

    async def close(self):
        pass


def ctx(s, probes=None, **kw):
    probes = probes or good_http(FakeProbes())
    kw.setdefault("modal_cli", lambda a, e: CliResult(0, "ok"))
    kw.setdefault("calendar_factory", Cal)
    kw.setdefault("service_status", lambda: ServiceStatus(True, True, "running"))
    return Ctx(s, probes, **kw)


def by_name(results):
    return {r.name: r for r in results}


async def test_everything_green(full):
    results = await run_doctor(ctx(full))
    assert [r for r in results if r.status != OK] == [], format_report(results)
    assert exit_code(results) == 0 and "Everything is green" in format_report(results)


async def test_each_missing_piece_is_caught_with_a_fix(settings):
    results = by_name(await run_doctor(ctx(settings, FakeProbes(tools=()), service_status=lambda: ServiceStatus(False, False, "x"))))
    for name in ("Docker", "ffmpeg", "Attendee", "Saras's Google sign-in", "Modal", "Voice sample", "Gemini", "Gmail", "GitHub"):
        assert results[name].status == FAIL, name
        assert results[name].fix, name
    assert results["Calendar access"].status == SKIP
    assert results["Staying awake"].status == FAIL  # no systemd-inhibit


async def test_rejected_keys_are_failures_not_crashes(full):
    p = FakeProbes()
    p.http["http://localhost:8000/api/v1/bots"] = HttpAnswer(401)
    p.http[p.gemini_base] = HttpAnswer(400)
    p.http[p.github_base] = HttpAnswer(401)
    p.smtp_error = "the password was refused"
    r = by_name(await run_doctor(ctx(full, p)))
    assert all(r[n].status == FAIL for n in ("Attendee", "Gemini", "GitHub", "Gmail"))
    assert "refused" in r["Gmail"].detail


async def test_docker_installed_but_stopped(full):
    p = good_http(FakeProbes())
    p.commands["docker"] = (1, "Cannot connect to the Docker daemon")
    r = by_name(await run_doctor(ctx(full, p)))
    assert r["Docker"].status == FAIL and "Start Docker" in r["Docker"].fix


async def test_github_repo_not_readable(full):
    p = good_http(FakeProbes())
    p.http[f"{p.github_base}/repos/"] = HttpAnswer(404)
    r = by_name(await run_doctor(ctx(full, p)))
    assert r["GitHub"].status == FAIL and "acme/api" in r["GitHub"].detail


async def test_placeholder_owner_fails(full):
    s = dataclasses.replace(full, owner=dataclasses.replace(full.owner, name="Your Name", email="you@example.com"))
    assert by_name(await run_doctor(ctx(s)))["Your details"].status == FAIL


async def test_disk_levels(full):
    for free, want in ((1.0, FAIL), (3.0, WARN), (40.0, OK)):
        r = by_name(await run_doctor(ctx(full, good_http(FakeProbes(free_gb=free)))))
        assert r["Disk space"].status == want


async def test_apple_silicon_warns(full):
    r = by_name(await run_doctor(ctx(full, good_http(FakeProbes(os="mac", machine="arm64")))))
    assert r["Platform"].status == WARN


async def test_exposed_audio_server_fails(full):
    s = dataclasses.replace(full, realtime_host="0.0.0.0")
    assert by_name(await run_doctor(ctx(s)))["Nothing listens beyond this computer"].status == FAIL


async def test_awake_states(full):
    stale = dataclasses.replace(full, state_dir=full.state_dir / "other")
    no_service = lambda: ServiceStatus(False, False, "not installed")  # noqa: E731
    r = by_name(await run_doctor(ctx(stale, service_status=no_service)))["Staying awake"]
    assert r.status == WARN and "service install" in r.fix
    r = by_name(await run_doctor(ctx(stale)))["Staying awake"]
    assert r.status == WARN and "next login" in r.detail
    assert by_name(await run_doctor(ctx(full)))["Staying awake"].status == OK


async def test_modal_over_budget_and_refused_token(full):
    from saras.speech.budget import UsageLog

    log = UsageLog.for_settings(full)
    t = time.time() - 3600 * 60
    log.start(t)
    log.end(t + 3600 * 50)
    r = by_name(await run_doctor(ctx(full, modal_cli=lambda a, e: CliResult(0, ""))))["Modal"]
    assert r.status in (OK, WARN)
    r = by_name(await run_doctor(ctx(full, modal_cli=lambda a, e: CliResult(1, "bad"))))["Modal"]
    assert r.status == FAIL


async def test_a_crashing_check_does_not_hide_the_others(full):
    async def boom(c):
        raise RuntimeError("x")

    results = await run_doctor(ctx(full), checks=[boom, checks.check_ffmpeg])
    assert [r.status for r in results] == [FAIL, OK]


async def test_secrets_never_printed(full):
    text = format_report(await run_doctor(ctx(full)))
    for secret in ("gem-KEY", "ghp-TOKEN", "app-pass"):
        assert secret not in text
