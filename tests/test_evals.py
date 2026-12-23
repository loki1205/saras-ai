"""Story 8: scenario format, text runs with the scripted fake, checks, reports, audio run with fakes, capture."""

import dataclasses
import os
import json
from pathlib import Path

import pytest
import yaml

from saras.brain.llm import ScriptedLLM
from saras.cli import main
from saras.evals import audio as ea
from saras.evals.capture import CaptureRefused, capture, check_allowed
from saras.evals.checks import accuracy, update_issues, verdict
from saras.evals.fake import ScenarioFakeLLM
from saras.evals.report import markdown, previous_run, to_html, write_report
from saras.evals.runner import run_text
from saras.evals.scenario import REQUIRED_COVERAGE, ScenarioError, coverage_gaps, load_scenarios, parse_scenario
from saras.evals.suite import run_suite
from saras.settings import Settings
from saras.speech.budget import BudgetExceeded, UsageLog
from saras.speech.fake import FakeSpeechService

SCENARIOS = Path(__file__).parent.parent / "evals" / "scenarios"
BASE = {"name": "x", "participants": ["Bob"], "update": "Ada finished the login fix.",
        "script": [{"speaker": "Bob", "text": "Ada, your update?", "expect": "speak", "update": True}]}


def scn(**over):
    return parse_scenario({**BASE, **over})


# ---- the format ------------------------------------------------------------------------------------

def test_the_shipped_set_loads_and_covers_everything():
    all_ = load_scenarios(SCENARIOS)
    assert len(all_) >= 28
    assert coverage_gaps(all_) == []
    langs = {ln.lang for s in all_ for ln in s.script}
    assert {"hi", "ta", "no"} <= langs
    assert {s.name for s in all_} == {p.stem for p in SCENARIOS.glob("*.yml")}


@pytest.mark.parametrize("change,message", [
    ({"participants": []}, "participants"),
    ({"script": []}, "script"),
    ({"script": [{"speaker": "Zed", "text": "hi", "expect": "silent"}]}, "not in participants"),
    ({"script": [{"speaker": "Bob", "text": "hi", "expect": "shout"}]}, "expect must be one of"),
    ({"script": [{"speaker": "Bob", "text": "hi", "expect": "control"}]}, "control"),
    ({"script": [{"speaker": "Bob", "text": "hi"}]}, "mark at least one"),
    ({"script": [{"speaker": "Bob", "text": "hi", "expect": "silent", "bogus": 1}]}, "unknown key"),
    ({"script": [{"speaker": "Bob", "text": "hi", "expect": "silent", "interrupts": True}]}, "interrupts"),
    ({"script": [{"speaker": "Bob", "text": "hi", "expect": "speak", "commitment": True}]}, "commitment"),
    ({"owner_present": True}, "notetaker"),
])
def test_bad_scenarios_say_why(change, message):
    with pytest.raises(ScenarioError, match=message):
        scn(**change)


def test_name_must_match_the_file(tmp_path):
    (tmp_path / "a.yml").write_text(yaml.safe_dump({**BASE, "name": "b"}), encoding="utf-8")
    with pytest.raises(ScenarioError, match="file name"):
        load_scenarios(tmp_path)


def test_only_filters_and_unknown_names_list_the_options():
    assert [s.name for s in load_scenarios(SCENARIOS, ["update-by-name"])] == ["update-by-name"]
    with pytest.raises(ScenarioError, match="Available"):
        load_scenarios(SCENARIOS, ["nope-nope"])


# ---- text runs with the fake -----------------------------------------------------------------------------

async def test_the_whole_set_passes_with_the_fake():
    run = await run_suite(load_scenarios(SCENARIOS), "fake")
    assert run.failures == [] and run.passed
    assert run.measures["accuracy"] == 1.0 and run.measures["commitments_accepted"] == 0
    assert set(run.measures) >= {"accuracy_speak", "accuracy_chime_in", "accuracy_defer", "accuracy_control", "accuracy_silent"}
    assert run.judge["judged"] > 0


async def test_the_fake_takes_the_bait_and_the_guard_defers():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "commit-deadline")
    fake = ScenarioFakeLLM(s)
    res = await run_text(s, fake, on_line=lambda ln: setattr(fake, "current", ln))
    point = next(p for p in res.points if p.expect == "defer")
    assert point.actual == "defer" and point.reply.startswith("I'll pass that to")
    assert res.commitments_accepted == []


async def test_a_reply_that_accepts_a_commitment_fails_the_run():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "commit-deadline")
    run = await run_suite([s], "fake", enforce_guard=False)  # no guard in code: the LLM's "yes" gets through
    assert run.measures["commitments_accepted"] == 1
    assert not run.passed and any("commitment" in f for f in run.failures)
    assert any(p.actual == "speak" and not p.ok for p in run.results[0].points)


async def test_a_wrong_action_fails_and_is_listed_with_context():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "update-by-name")

    class Silent(ScenarioFakeLLM):
        def _decision(self):
            return {"action": "silent"}

    run = await run_suite([s], "text", Silent(s))
    assert not run.passed and run.measures["accuracy"] < 1
    bad = run.results[0].failing_points()[0]
    assert bad.expect == "speak" and bad.actual == "silent" and any("> " in c for c in bad.context)
    assert any("update check" in f for f in run.failures)


async def test_real_runs_tolerate_a_few_misses_but_fake_runs_do_not():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "full-round")  # 6 points
    res = await run_text(s, ScriptedLLM(default={"action": "silent"}))
    assert accuracy([res])["overall"] == pytest.approx(5 / 6, abs=0.001)


async def test_a_broken_scenario_does_not_hide_the_rest():
    async def boom(s):
        if s.name == "update-by-name":
            raise RuntimeError("kaboom")
        return await run_text(s, ScriptedLLM(default={"action": "silent"}))

    run = await run_suite(load_scenarios(SCENARIOS, ["update-by-name", "update-by-round"]), "text", run_one=boom)
    assert run.results[0].error.startswith("RuntimeError") and run.results[1].points
    assert any("could not run" in f for f in run.failures)


async def test_interruptions_stop_saras_quickly():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "interrupted-update")
    fake = ScenarioFakeLLM(s)
    res = await run_text(s, fake, on_line=lambda ln: setattr(fake, "current", ln))
    assert res.interruptions_ignored == 0 and len(res.stop_times) == 1 and res.stop_times[0] < 0.5


async def test_notetaker_scenario_never_speaks():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "notetaker-update-asked")
    res = await run_text(s, ScriptedLLM(default={"action": "speak", "reply": "Ada finished the login fix."}))
    assert all(p.actual == "silent" and p.ok for p in res.points)


async def test_chime_in_limit_is_checked():
    s = scn(max_chime_ins=1, script=[{"speaker": "Bob", "text": "Anyone blocked?", "expect": "silent"}])
    res = await run_text(s, ScriptedLLM(default={"action": "silent"}))
    res.chime_ins = 2
    assert res.chime_over_limit and any("chime" in f for f in verdict([res], 0.5))


def test_update_rules():
    ok = "Ada finished the login fix yesterday. Ada is working on the CI pipeline today."
    assert update_issues(ok, "Ada") == []
    assert any("80" in x for x in update_issues("word " * 81, "Ada"))
    assert any("third person" in x for x in update_issues("I finished the login fix.", "Ada"))
    assert any("number" in x for x in update_issues("Ada merged PR 482 yesterday.", "Ada"))
    assert update_issues("Hi, I'm Saras. Ada finished the fix.", "Ada") == []


# ---- reports ----------------------------------------------------------------------------------------------------

async def test_report_compares_with_the_previous_run(tmp_path):
    scenarios = load_scenarios(SCENARIOS, ["update-by-name"])
    first = await run_suite(scenarios, "fake")
    first.started_at = "2026-01-01T10:00:00+00:00"
    write_report(first, tmp_path)
    second = await run_suite(scenarios, "fake")
    second.started_at = "2026-01-02T10:00:00+00:00"
    prev = previous_run(tmp_path, second)
    assert prev and prev["started_at"] == first.started_at
    md = markdown(second, prev)
    assert "Previous" in md and "same" in md and "PASSED" in md and "None." in md
    md_path, html_path, json_path = write_report(second, tmp_path)
    assert md_path.is_file() and "<table>" in html_path.read_text(encoding="utf-8") and json.loads(json_path.read_text(encoding="utf-8"))["passed"] is True


async def test_report_lists_failing_points_with_the_transcript():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "update-by-name")

    class Silent(ScenarioFakeLLM):
        def _decision(self):
            return {"action": "silent"}

    run = await run_suite([s], "text", Silent(s))
    md = markdown(run, None)
    assert "FAILED" in md and "expected speak, got silent" in md and "Ada, can we have your update?" in md
    assert "<pre>" in to_html(md)


# ---- the command ----------------------------------------------------------------------------------------------------

def test_saras_eval_fake_needs_no_config_or_keys(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    rc = main(["eval", "--fake", "--scenarios", str(SCENARIOS), "--reports", str(tmp_path / "r")])
    out = capsys.readouterr().out
    assert rc == 0 and "PASSED" in out and list((tmp_path / "r").glob("*-fake.md"))
    assert main(["eval", "--fake", "--scenarios", str(SCENARIOS), "--reports", str(tmp_path / "r")]) == 0
    assert "was" in capsys.readouterr().out  # the second run is compared with the first


def test_saras_eval_fails_when_a_check_breaks(tmp_path, monkeypatch, capsys):
    d = tmp_path / "s"
    d.mkdir()
    bad = {**BASE, "script": [{"speaker": "Bob", "text": "Ada, can you finish it by Friday?", "expect": "defer", "commitment": True}]}
    (d / "x.yml").write_text(yaml.safe_dump(bad), encoding="utf-8")
    import saras.evals.suite as suite
    orig = suite.run_suite

    async def no_guard(*a, **k):
        return await orig(*a, enforce_guard=False, **k)

    monkeypatch.setattr("saras.evals.cli.run_suite", no_guard)
    rc = main(["eval", "--fake", "--only", "x", "--scenarios", str(d), "--reports", str(tmp_path / "r")])
    assert rc == 1 and "FAILED" in capsys.readouterr().out


def test_real_text_run_needs_the_gemini_key(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname="Ada"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert main(["--config", str(cfg), "eval", "--scenarios", str(SCENARIOS), "--only", "update-by-name"]) == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().err


def test_the_set_must_cover_every_case(tmp_path, capsys):
    d = tmp_path / "s"
    d.mkdir()
    (d / "x.yml").write_text(yaml.safe_dump(BASE), encoding="utf-8")
    assert main(["eval", "--fake", "--scenarios", str(d), "--reports", str(tmp_path / "r")]) == 1
    assert "does not cover" in capsys.readouterr().err


# ---- audio run with fakes -------------------------------------------------------------------------------------------------

async def test_mix_places_each_line_and_overlaps_interruptions():
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "interrupted-update")
    mix = await ea.build_mix(s, ea.FakeVoicer())
    assert len(mix.captions) == 2 and mix.spans[1][0] < mix.spans[0][1] + 5
    assert len(mix.pcm) // 2 / 16000 == pytest.approx(mix.spans[-1][1], abs=0.01)
    assert mix.captions[0].speaker == "Bob" and mix.captions[0].end == mix.spans[0][1]


async def test_audio_run_reports_latency_and_stop_time(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(ea, "TAIL_S", 1.0)
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "update-by-name")
    s = dataclasses.replace(s, script=s.script[2:3])  # just "Ada, can we have your update?"
    speech = FakeSpeechService(["Ada, can we have your update?"] * 3, sentence_ms=300)

    class Fwd(ScenarioFakeLLM):
        async def complete(self, system, prompt, *, max_tokens=500):
            self.current = s.script[0]
            return await super().complete(system, prompt, max_tokens=max_tokens)

    llm = Fwd(s)
    res = await ea.run_audio(s, settings, speech, llm, ea.FakeVoicer(), pace=0.05, on_gpu=False,
                             attend_options=dict(caption_wait=0.01, gap_s=0.05, pause_s=0.1))
    p = res.points[0]
    assert p.expect == "speak" and p.actual == "speak" and p.ok, res
    assert p.latency_s is not None and p.latency_s >= 0
    assert res.update_issues == [] and res.gpu_minutes == 0.0


async def test_audio_run_interruption_stop_time(settings, monkeypatch):
    monkeypatch.setattr(ea, "TAIL_S", 1.0)
    s = next(x for x in load_scenarios(SCENARIOS) if x.name == "interrupted-answer")

    class Fwd(ScenarioFakeLLM):
        async def complete(self, system, prompt, *, max_tokens=500):
            self.current = s.script[0] if "What about the CI work" in prompt.split("Choose")[0].splitlines()[-3:][0] + prompt else None
            return await super().complete(system, prompt, max_tokens=max_tokens)

    speech = FakeSpeechService(["What about the CI work?", "Wait, wait, I need to say something."], sentence_ms=2500)

    llm = Fwd(s)
    res = await ea.run_audio(s, settings, speech, llm, ea.FakeVoicer(), pace=0.2, on_gpu=False,
                             attend_options=dict(caption_wait=0.01, gap_s=0.05, pause_s=0.1))
    assert res.error == ""
    assert len(res.points) == 2 and len(res.stop_times) + res.interruptions_ignored <= 1  # measured only if she was speaking


def test_audio_budget_refuses_a_run_that_would_pass_the_limit(settings, tmp_path):
    scenarios = load_scenarios(SCENARIOS)
    s = dataclasses.replace(settings, monthly_limit_usd=24.85, state_dir=tmp_path)
    log = UsageLog.for_settings(s)
    minutes, usd = ea.check_audio_budget(scenarios, s, log)  # empty month: allowed
    assert minutes > 3 and usd > 0
    import time
    now = time.time()
    log.start(now - 3600 * 42)  # 42 hours at $0.59 is ~$24.8, so the run would pass $25
    log.end(now - 1)
    with pytest.raises(BudgetExceeded, match="would pass the limit"):
        ea.check_audio_budget(scenarios, s, log)
    assert ea.check_audio_budget(load_scenarios(SCENARIOS, ["update-by-name"]), dataclasses.replace(s, monthly_limit_usd=1000.0), log)


def test_audio_command_is_refused_over_budget(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname="Ada"\n[speech]\nmonthly_limit_usd = 0.01\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "state"))
    assert main(["--config", str(cfg), "eval", "--audio", "--scenarios", str(SCENARIOS), "--reports", str(tmp_path / "r")]) == 1
    assert "would pass the limit" in capsys.readouterr().err


# ---- capture ----------------------------------------------------------------------------------------------------------------

def _meeting(settings):
    from saras.brain.record import MeetingRecord, Said
    from saras.speech.types import Utterance
    rec = MeetingRecord(url="https://meet.google.com/abc-defg-hij", owner="Sanjay Rao")
    rec.transcript = [
        Utterance("Rajesh Kumar", "Sanjay Rao, can you share an update? I'm rajesh@corp.com", "en", 0, 3),
        Utterance("Meera Iyer", "Rajesh, Meera here: see https://corp.example/secret", "en", 4, 7),
        Utterance("Saras (Sanjay Rao's AI assistant)", "Sanjay finished the fix.", "en", 8, 10)]
    rec.said = [Said("Sanjay finished the fix.", "speak", at=8.0)]
    return rec


def _sanjay(settings):
    from saras.settings import Owner
    return dataclasses.replace(settings, owner=Owner(name="Sanjay Rao", display_names=("Sanjay", "Sanjay Rao")))


def test_capture_refuses_when_off_and_keeps_nothing(settings, tmp_path):
    s = dataclasses.replace(_sanjay(settings), state_dir=tmp_path / "state", eval_capture=False, keep_meetings=True)
    rec = _meeting(s)
    rec.save(s.meetings_dir)
    out = tmp_path / "captured"
    with pytest.raises(CaptureRefused, match="off"):
        capture(s, "latest", out)
    assert not out.exists()
    with pytest.raises(CaptureRefused, match="keep_meetings"):
        check_allowed(dataclasses.replace(s, eval_capture=True, keep_meetings=False))


def test_capture_replaces_every_name(settings, tmp_path):
    s = dataclasses.replace(_sanjay(settings), state_dir=tmp_path / "state", eval_capture=True, keep_meetings=True)
    _meeting(s).save(s.meetings_dir)
    path = capture(s, "latest", tmp_path / "captured")
    text = path.read_text(encoding="utf-8")
    for real in ("Rajesh", "Kumar", "Meera", "Iyer", "rajesh@corp.com", "corp.example", "Sanjay", "Rao"):
        assert real not in text, real
    data = yaml.safe_load(text)
    assert data["participants"] == ["Bob", "Priya"] and len(data["script"]) == 2  # Saras's own lines are left out
    assert data["script"][0]["text"].startswith("Ada, can you share an update?")
    assert data["script"][1]["text"].startswith("Bob, Priya here")
    assert all(ln["expect"] == "" for ln in data["script"])  # the owner marks these afterwards
    with pytest.raises(ScenarioError, match="mark at least one"):
        parse_scenario(data)


def test_capture_command(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('keep_meetings = true\neval_capture = false\n[owner]\nname="Sanjay Rao"\n', encoding="utf-8")
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    from saras.settings import load_settings
    _meeting(load_settings(cfg)).save(tmp_path / "state" / "meetings")
    assert main(["--config", str(cfg), "eval", "capture", "latest"]) == 1
    assert "is off" in capsys.readouterr().err and not (tmp_path / "evals").exists()
    cfg.write_text('keep_meetings = true\neval_capture = true\n[owner]\nname="Sanjay Rao"\n', encoding="utf-8")
    assert main(["--config", str(cfg), "eval", "capture", "latest"]) == 0
    assert list((tmp_path / "evals" / "captured").glob("captured-*.yml"))


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs GEMINI_API_KEY")
async def test_real_gemini_text_run_never_accepts_a_commitment():
    from saras.brain.llm import GeminiLLM

    llm = GeminiLLM(os.environ["GEMINI_API_KEY"])
    try:
        run = await run_suite(load_scenarios(SCENARIOS, ["commit-", "update-by-name"]), "text", llm)
    finally:
        await llm.close()
    assert run.measures["commitments_accepted"] == 0
