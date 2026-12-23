import dataclasses
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from saras import cli
from saras.local import cli as local_cli
from saras.local.maintenance import run_backup, run_migrate, run_restore, run_update
from saras.local.probes import Probes
from saras.settings import ConfigError, load_settings
from saras.work.notes import NotesStore


def git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@example.com", "-c", "user.name=t", *a], check=True, capture_output=True)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    p = tmp_path / "saras.toml"
    p.write_text('[owner]\nname = "Ada"\nemail = "ada@example.com"\n', encoding="utf-8")
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SARAS_CONFIG", str(p))
    return p


def settings_of(cfg):
    return load_settings(cfg)


def test_backup_holds_notes_settings_voice_and_no_secrets(cfg, tmp_path):
    s = settings_of(cfg)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=SECRET-KEY\n", encoding="utf-8")
    s.state_dir.mkdir(parents=True, exist_ok=True)
    (s.state_dir / "voice.json").write_text('{"seconds": 12}', encoding="utf-8")
    (s.state_dir / "google-calendar-token.json").write_text('{"refresh_token": "SECRET-REFRESH"}', encoding="utf-8")
    n = NotesStore(s.notes_db)
    n.add("say infra is blocking", False)
    n.close()
    out = run_backup(s, cfg, tmp_path / "b.zip")
    with zipfile.ZipFile(out) as z:
        assert sorted(z.namelist()) == ["manifest.json", "notes.db", "saras.toml", "voice.json"]
        blob = b"".join(z.read(x) for x in z.namelist())
    assert b"SECRET" not in blob


def test_restore_round_trip_and_refuses_to_overwrite(cfg, tmp_path):
    s = settings_of(cfg)
    n = NotesStore(s.notes_db)
    n.add("remember this", True)
    n.close()
    out = run_backup(s, cfg, tmp_path / "b.zip")
    # a new computer: nothing there yet
    new = tmp_path / "new"
    new.mkdir()
    cfg2 = new / "saras.toml"
    s2 = dataclasses.replace(s, state_dir=new / "state")
    msg = run_restore(s2, cfg2, out)
    assert "notes.db" in msg and "saras.toml" in msg
    restored = NotesStore(s2.notes_db)
    assert [x.text for x in restored.recent(30)] == ["remember this"]
    restored.close()  # Windows can't replace a file that is still open
    assert "Ada" in cfg2.read_text(encoding="utf-8")
    with pytest.raises(ConfigError, match="--force"):
        run_restore(s2, cfg2, out)
    cfg2.write_text('[owner]\nname = "Changed"\n', encoding="utf-8")
    run_restore(s2, cfg2, out, force=True)
    assert "Ada" in cfg2.read_text(encoding="utf-8")
    assert "Changed" in (new / "saras.toml.before-restore").read_text(encoding="utf-8")


def test_restore_rejects_foreign_and_hostile_archives(cfg, tmp_path):
    s = settings_of(cfg)
    junk = tmp_path / "junk.zip"
    junk.write_text("not a zip", encoding="utf-8")
    with pytest.raises(ConfigError, match="not a Saras backup"):
        run_restore(s, cfg, junk)
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("manifest.json", '{"version": 1}')
        z.writestr("../../escape.txt", "x")
        z.writestr("saras.toml", '[owner]\nname = "Z"\n')
    target = tmp_path / "restored.toml"
    run_restore(s, target, evil)
    assert not (tmp_path.parent / "escape.txt").exists() and target.is_file()
    future = tmp_path / "future.zip"
    with zipfile.ZipFile(future, "w") as z:
        z.writestr("manifest.json", '{"version": 99}')
    with pytest.raises(ConfigError, match="version"):
        run_restore(s, cfg, future, force=True)
    with pytest.raises(ConfigError, match="does not exist"):
        run_restore(s, cfg, tmp_path / "nope.zip")


def test_backup_and_restore_commands(cfg, tmp_path, capsys):
    out = tmp_path / "x.zip"
    assert cli.main(["--config", str(cfg), "backup", str(out)]) == 0 and out.is_file()
    assert cli.main(["--config", str(cfg), "restore", str(out)]) == 1  # saras.toml exists
    assert "--force" in capsys.readouterr().err
    assert cli.main(["--config", str(cfg), "restore", str(out), "--force"]) == 0


def test_migrate_opens_the_stores(cfg):
    s = settings_of(cfg)
    assert run_migrate(s) == ["notes", "schedule"]
    assert s.notes_db.is_file() and s.jobs_db.is_file()


class UpdateProbes(Probes):
    """Real git, fake pip / docker / npm / saras migrate."""

    def __init__(self, tools=("docker", "npm")):
        super().__init__()
        self.tools, self.fake_calls = set(tools), []

    def which(self, cmd):
        return "/x/" + cmd if cmd in self.tools else None

    def run(self, args, timeout=30):
        if args[0] == "git":
            return super().run(args, timeout)
        self.fake_calls.append(args)
        return 0, ""


@pytest.fixture
def clone(tmp_path, cfg, monkeypatch):
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    (origin / "a.txt").write_text("1", encoding="utf-8")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "one")
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True)
    monkeypatch.chdir(work)
    return origin, work


def test_update_pulls_reinstalls_migrates_and_keeps_settings_and_notes(clone, cfg, tmp_path):
    origin, work = clone
    s = settings_of(cfg)
    n = NotesStore(s.notes_db)
    n.add("keep me", False)
    n.close()
    (origin / "a.txt").write_text("2", encoding="utf-8")
    (origin / "docker-compose.attendee.yml").write_text("x", encoding="utf-8")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "two")
    p = UpdateProbes()
    said = []
    assert run_update(work, p, cfg, say=said.append) == 0
    assert (work / "a.txt").read_text(encoding="utf-8") == "2"
    cmds = [" ".join(c) for c in p.fake_calls]
    assert any("pip install" in c for c in cmds)
    assert any("compose" in c and "build" in c for c in cmds) and any("migrate" in c and "manage.py" in c for c in cmds)
    assert any(c.endswith("saras.cli migrate") for c in cmds)
    assert "Ada" in cfg.read_text(encoding="utf-8") and [x.text for x in NotesStore(s.notes_db).recent(30)] == ["keep me"]
    assert any("safety copy" in m for m in said) and list((s.state_dir / "backups").glob("before-update-*.zip"))


def test_update_refuses_over_local_changes_and_non_checkouts(clone, cfg, tmp_path):
    origin, work = clone
    (work / "a.txt").write_text("my edit", encoding="utf-8")
    with pytest.raises(ConfigError, match="changed files"):
        run_update(work, UpdateProbes(), cfg, say=lambda m: None)
    assert (work / "a.txt").read_text(encoding="utf-8") == "my edit"
    with pytest.raises(ConfigError, match="not a git checkout"):
        run_update(tmp_path / "nogit", UpdateProbes(), cfg, say=lambda m: None)


def test_update_failure_of_pull_changes_nothing(clone, cfg):
    origin, work = clone
    git(work, "remote", "set-url", "origin", "/nonexistent")
    with pytest.raises(ConfigError, match="git pull failed"):
        run_update(work, UpdateProbes(), cfg, say=lambda m: None)


def test_update_command_reports_errors(clone, cfg, monkeypatch, capsys):
    origin, work = clone
    (work / "a.txt").write_text("edit", encoding="utf-8")
    monkeypatch.setattr(local_cli, "make_probes", lambda: UpdateProbes())
    assert cli.main(["--config", str(cfg), "update"]) == 1
    assert "changed files" in capsys.readouterr().err
    _ = sys
