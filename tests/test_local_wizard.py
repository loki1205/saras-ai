import json
import shutil
from pathlib import Path

import pytest

from saras.local import checks
from saras.local.checks import OK
from saras.local.probes import HttpAnswer
from saras.local.service import ServiceStatus
from saras.local.wizard import KEYS, Hooks, IO, Wizard, load_progress
from saras.settings import load_settings
from saras.speech.gpu import CliResult
from tests.fake_probes import FakeProbes, good_http

ROOT = Path(__file__).resolve().parents[1]


class Scripted(IO):
    def __init__(self, answers):
        self.answers, self.out, self.asked = list(answers), [], []

    def say(self, text=""):
        self.out.append(text)

    def ask(self, prompt, default="", secret=False):
        self.asked.append(prompt)
        a = self.answers.pop(0) if self.answers else "skip"
        return (a or default).strip()

    @property
    def text(self):
        return "\n".join(self.out)


@pytest.fixture
def home(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    for f in ("saras.example.toml", ".env.example"):
        shutil.copy(ROOT / f, proj / f)
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "state"))
    for k in ("GEMINI_API_KEY", "ATTENDEE_API_KEY", "SARAS_GITHUB_TOKEN", "GMAIL_APP_PASSWORD", "GMAIL_ADDRESS", "MODAL_TOKEN_ID",
              "MODAL_TOKEN_SECRET", "SARAS_SPEECH_SECRET", "SARAS_GOOGLE_CLIENT_FILE", "BRIEFING_TO", "SARAS_CONFIG"):
        monkeypatch.delenv(k, raising=False)
    return proj


def _write(path, text="{}"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make(home, answers, probes=None, hooks=None):
    io = Scripted(answers)
    probes = probes or good_http(FakeProbes())
    w = Wizard(io, probes, home / "saras.toml", home, hooks or Hooks(calendar_connect=lambda s: _write(s.google_token_file),
               voice_upload=lambda s, p: _write(s.state_dir / "voice.json"),
               service_install=lambda: "Installed"))
    w.ctx_extra = {"modal_cli": lambda a, e: CliResult(0, "ok"), "calendar_factory": CalFake,
                   "service_status": lambda: ServiceStatus(False, False, "")}
    return w, io, probes


class CalFake:
    def __init__(self, s):
        pass

    async def list_events(self, a, b):
        return []

    async def close(self):
        pass


def env(home):
    return (home / ".env").read_text(encoding="utf-8")


def test_first_step_writes_the_owner_into_saras_toml(home):
    w, io, _ = make(home, ["Ada Example", "Ada, Ada E", "ada@example.com", "Europe/Oslo"])
    assert w.run_step("you") == "done"
    s = load_settings(home / "saras.toml", env={}, env_file=home / ".env")
    assert (s.owner.name, s.owner.email, s.owner.time_zone, s.owner.display_names) == ("Ada Example", "ada@example.com", "Europe/Oslo", ("Ada", "Ada E"))


def test_bad_time_zone_is_refused_then_retried(home):
    w, io, _ = make(home, ["Ada", "", "ada@example.com", "Mars/Base", "", "Ada", "", "ada@example.com", "Europe/Oslo"])
    # second pass: Enter keeps defaults for name/names/email, then a good zone
    assert w.run_step("you") == "done"
    assert "not a time zone" in io.text


def test_key_is_checked_as_entered_and_failure_offers_skip(home):
    p = good_http(FakeProbes())
    p.http[p.gemini_base] = HttpAnswer(403)
    w, io, _ = make(home, ["bad-key", "s"], p)
    assert w.run_step("gemini") == "skipped"
    assert "NOT WORKING" in io.text and "fix:" in io.text
    assert "GEMINI_API_KEY=bad-key" in env(home)  # saved, so doctor reports it
    assert "bad-key" not in io.text  # never echoed
    assert p.requests[-1][1]["x-goog-api-key"] == "bad-key"


def test_retry_with_a_good_key(home):
    p = good_http(FakeProbes())
    p.http[p.gemini_base] = HttpAnswer(400)
    w, io, _ = make(home, ["bad", "", "good"], p)
    p.http[p.gemini_base] = HttpAnswer(400)
    # first check fails; fix the world before the retry
    orig = w.check

    def check(fn):
        r = orig(fn)
        p.http[p.gemini_base] = HttpAnswer(200, {})
        return r

    w.check = check
    assert w.run_step("gemini") == "done"
    assert "GEMINI_API_KEY=good" in env(home)


def test_blank_answer_skips_and_changes_nothing(home):
    w, io, _ = make(home, [""])
    assert w.run_step("gemini") == "skipped"
    assert "GEMINI_API_KEY=\n" in env(home)


def test_gmail_modal_github_attendee_steps(home):
    w, io, p = make(home, ["saras@example.com", "app-pass-word", "tok-id", "tok-secret", "ghp-x", "acme/api", "att-key"])
    assert w.run_step("gmail") == "done"
    assert p.smtp_calls[-1][2:] == ("saras@example.com", "app-pass-word")
    assert w.run_step("modal") == "done"
    assert "SARAS_SPEECH_SECRET=" in env(home) and "SARAS_SPEECH_SECRET=\n" not in env(home)
    assert w.run_step("github") == "done"
    assert load_settings(home / "saras.toml", env={}, env_file=home / ".env").github_repos == ("acme/api",)
    assert w.run_step("attendee") == "done"


def test_google_step_connects_and_checks_calendar(home, tmp_path):
    client = tmp_path / "client.json"
    client.write_text("{}", encoding="utf-8")
    w, io, _ = make(home, [str(client), "y"])
    assert w.run_step("google") == "done"
    assert "SARAS_GOOGLE_CLIENT_FILE=" in env(home)
    w2, io2, _ = make(home, [str(tmp_path / "nope.json"), "s"])
    assert w2.run_step("google") == "skipped"
    assert "is not a file" in io2.text


def test_voice_and_service_steps(home, tmp_path):
    wav = tmp_path / "v.wav"
    wav.write_bytes(b"x")
    w, io, _ = make(home, [str(wav), "y"])
    assert w.run_step("voice") == "done"
    assert w.run_step("service") == "done"


def test_progress_is_saved_and_resumes(home):
    answers = ["Ada", "", "ada@example.com", "Europe/Oslo"] + [""] * 20
    w, io, _ = make(home, answers)
    assert w.run() == 0
    s = w.settings()
    prog = load_progress(s)
    assert "you" in prog["done"] and "gemini" in prog["skipped"]
    # second run: only the unfinished steps are asked again
    w2, io2, _ = make(home, [""] * 20)
    w2.run()
    assert "Welcome back" in io2.text
    assert not any("Your name" in a for a in io2.asked)
    assert any("Gemini" in a for a in io2.asked)


def test_list_and_only_and_redo(home):
    w, io, _ = make(home, [])
    w.run(list_only=True)
    assert all(k in io.text for k in KEYS)
    with pytest.raises(ValueError):
        w.run(only="nope")
    w2, io2, _ = make(home, ["", ])
    w2.run(only="gemini")
    assert io2.asked and "Gemini" in io2.asked[0]


def test_env_file_keeps_other_lines_and_is_private(home):
    import os, stat

    before = (home / ".env.example").read_text(encoding="utf-8")
    w, io, _ = make(home, ["k1"])
    w.run_step("gemini")
    text = env(home)
    assert "# Copy to .env" in text and "ATTENDEE_API_KEY=" in text
    if os.name == "posix":
        assert stat.S_IMODE((home / ".env").stat().st_mode) == 0o600
    assert before.count("\n") <= text.count("\n")


def test_missing_example_files_say_what_to_do(tmp_path):
    w = Wizard(Scripted([]), FakeProbes(), tmp_path / "saras.toml", tmp_path)
    from saras.settings import ConfigError

    with pytest.raises(ConfigError, match="setup"):
        w.prepare_files()


def test_no_author_details_in_defaults():
    text = (ROOT / "saras.example.toml").read_text(encoding="utf-8") + (ROOT / ".env.example").read_text(encoding="utf-8")
    for word in ("loknath", "mishra"):
        assert word not in text.lower()


def test_nothing_about_the_author_is_in_the_code_docs_or_defaults():
    import subprocess

    files = subprocess.run(["git", "ls-files", "src", "docs", "README.md", "OWNER-SETUP.md", "saras.example.toml", ".env.example",
                            "setup.sh", "setup.ps1", "LICENSE", "pyproject.toml", ".github", "docker-compose.attendee.yml"],
                           cwd=ROOT, capture_output=True, text=True).stdout.split()
    hits = [f for f in files if (ROOT / f).is_file() and any(w in (ROOT / f).read_text(errors="ignore", encoding="utf-8").lower() for w in ("loknath", "mishra"))]
    assert hits == []


def test_voice_step_given_a_folder_lists_the_audio_there(home, tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (folder / "New Recording.m4a").write_bytes(b"x")
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    w, io, _ = make(home, [str(folder)])
    w.run_step("voice")
    assert "is a folder" in io.text and "New Recording.m4a" in io.text and "notes.txt" not in io.text


def test_voice_step_accepts_a_path_dragged_into_the_terminal(home, tmp_path):
    rec = tmp_path / "New Recording (2).m4a"
    rec.write_bytes(b"x")
    dragged = str(rec).replace(" ", "\\ ").replace("(", "\\(").replace(")", "\\)")
    w, io, _ = make(home, [dragged])
    assert w.run_step("voice") == "done"
