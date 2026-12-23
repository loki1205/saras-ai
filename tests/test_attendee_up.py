"""`saras attendee up` must work even when setup stopped before creating .env.attendee."""
import subprocess

from saras import cli


def test_first_start_creates_secrets_then_starts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / cli.COMPOSE_FILE).write_text("services: {}\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(cli, "_compose", lambda *a: calls.append(a) or 0)
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "DJANGO_SECRET_KEY=x\nCREDENTIALS_ENCRYPTION_KEY=y\n", ""))
    assert cli._attendee_up() == 0
    assert "DJANGO_SECRET_KEY=x" in (tmp_path / ".env.attendee").read_text(encoding="utf-8")
    assert calls == [("build",), ("up", "-d", "postgres", "redis"), ("run", "--rm", "app", "python", "manage.py", "migrate"), ("up", "-d")]


def test_later_starts_just_start(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / cli.COMPOSE_FILE).write_text("services: {}\n", encoding="utf-8")
    (tmp_path / ".env.attendee").write_text("DJANGO_SECRET_KEY=x\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(cli, "_compose", lambda *a: calls.append(a) or 0)
    assert cli._attendee_up() == 0
    assert calls == [("up", "-d")]


def test_failed_secret_creation_leaves_no_half_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / cli.COMPOSE_FILE).write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_compose", lambda *a: 0)
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "boom"))
    assert cli._attendee_up() == 1
    assert (tmp_path / ".env.attendee").read_text(encoding="utf-8") == ""  # empty: the next run tries again


def test_wrong_folder_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli._attendee_up() == 1
    assert "saras-ai folder" in capsys.readouterr().err
