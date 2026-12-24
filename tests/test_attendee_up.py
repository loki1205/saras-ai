import pytest
"""`saras attendee up` must work even when setup stopped early, and must set up Attendee's database every time."""
import subprocess

from saras import cli



@pytest.fixture(autouse=True)
def _key_already_set(monkeypatch):
    monkeypatch.setenv("ATTENDEE_API_KEY", "set-by-test")  # so attendee up does not try to make one

def _ok(stdout=""):
    return lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout, "")


def _proj(tmp_path, monkeypatch, secrets=None):
    monkeypatch.chdir(tmp_path)
    (tmp_path / cli.COMPOSE_FILE).write_text("services: {}\n", encoding="utf-8")
    if secrets is not None:
        (tmp_path / ".env.attendee").write_text(secrets, encoding="utf-8")
    calls = []
    monkeypatch.setattr(cli, "_compose", lambda *a: calls.append(a) or 0)
    return calls


def test_first_start_creates_secrets_migrates_and_starts(tmp_path, monkeypatch):
    calls = _proj(tmp_path, monkeypatch)
    runs = []
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **k: runs.append(cmd[-2:]) or subprocess.CompletedProcess(cmd, 0, "DJANGO_SECRET_KEY=x\nCREDENTIALS_ENCRYPTION_KEY=y\n", ""))
    assert cli._attendee_up() == 0
    assert "DJANGO_SECRET_KEY=x" in (tmp_path / ".env.attendee").read_text(encoding="utf-8")
    assert calls == [("build",), ("up", "-d", "postgres", "redis"), ("up", "-d")]
    assert runs == [["python", "init_env.py"], ["migrate", "--noinput"]]


def test_later_starts_migrate_then_start(tmp_path, monkeypatch):
    calls = _proj(tmp_path, monkeypatch, "DJANGO_SECRET_KEY=x\n")
    monkeypatch.setattr(cli.subprocess, "run", _ok())
    assert cli._attendee_up() == 0
    assert calls == [("up", "-d", "postgres", "redis"), ("up", "-d")]


def test_migrate_retries_while_postgres_starts(tmp_path, monkeypatch):
    _proj(tmp_path, monkeypatch, "DJANGO_SECRET_KEY=x\n")
    results = iter([subprocess.CompletedProcess([], 1, "", "could not connect to server"), subprocess.CompletedProcess([], 0, "", "")])
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: next(results))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert cli._attendee_up() == 0


def test_old_database_settings_say_how_to_reset(tmp_path, monkeypatch, capsys):
    calls = _proj(tmp_path, monkeypatch, "DJANGO_SECRET_KEY=x\n")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", 'FATAL:  password authentication failed for user "attendee_development_user"'))
    assert cli._attendee_up() == 1
    assert "down -v" in capsys.readouterr().err
    assert ("up", "-d") not in calls


def test_failed_secret_creation_leaves_no_half_file(tmp_path, monkeypatch):
    _proj(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "boom"))
    assert cli._attendee_up() == 1
    assert (tmp_path / ".env.attendee").read_text(encoding="utf-8") == ""  # empty: the next run tries again


def test_wrong_folder_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli._attendee_up() == 1
    assert "saras-ai folder" in capsys.readouterr().err


def test_attendee_key_is_created_and_saved_when_missing(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from saras import cli

    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=x\n", encoding="utf-8")
    monkeypatch.delenv("ATTENDEE_API_KEY", raising=False)
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="noise\nSARAS_ATTENDEE_KEY=abc123\n", stderr="")

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli._ensure_attendee_key(env, tries=1, wait_s=0)
    assert "ATTENDEE_API_KEY=abc123" in env.read_text(encoding="utf-8")
    assert "manage.py" in calls[0]
    calls.clear()
    assert cli._ensure_attendee_key(env, tries=1, wait_s=0) and calls == []  # already there: nothing to do
