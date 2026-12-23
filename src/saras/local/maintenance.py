"""`saras update`, `saras backup`, `saras restore`, `saras migrate`.

Settings (`saras.toml`, `.env`) and notes live outside the tracked files, so updating the code never touches them."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

from ..settings import ConfigError, Settings, load_settings
from .probes import Probes

BACKUP_VERSION = 1
# A backup holds saras.toml, notes.db and voice.json. Never secrets: not .env, not tokens, not the Google sign-in.


# ---- migrate -------------------------------------------------------------------------


def run_migrate(settings: Settings) -> list[str]:
    """Open every local database so its schema is brought up to date (each store migrates itself on open)."""
    from ..auto.store import JobStore
    from ..work.notes import NotesStore

    done = []
    for name, opener in (("notes", lambda: NotesStore(settings.notes_db)), ("schedule", lambda: JobStore(settings.jobs_db))):
        opener().close()
        done.append(name)
    (settings.state_dir / "schema-version").write_text(str(BACKUP_VERSION), encoding="utf-8")
    return done


# ---- update --------------------------------------------------------------------------


def run_update(project: Path, probes: Probes, config: Path = Path("saras.toml"), say=print) -> int:
    project = Path(project)
    if not (project / ".git").exists():
        raise ConfigError(f"{project} is not a git checkout, so there is nothing to pull. Clone the repo to use `saras update`.")
    git = ["git", "-C", str(project)]
    code, out = probes.run([*git, "status", "--porcelain", "--untracked-files=no"])
    if code != 0:
        raise ConfigError(f"git failed: {out.strip()[-200:]}")
    if out.strip():
        raise ConfigError("You have changed files that Saras tracks, so it will not pull over them:\n" + out.strip()
                          + "\nCommit or stash them, then run `saras update` again. (saras.toml, .env and your notes are not affected.)")
    # a safety copy first: cheap, and `saras restore` brings it back
    try:
        settings = load_settings(config)
        stamp = time.strftime("%Y%m%d-%H%M")
        say(f"Saved a safety copy first: {run_backup(settings, config, settings.state_dir / 'backups' / f'before-update-{stamp}.zip')}")
    except ConfigError:
        pass  # no settings yet: nothing to save
    _, before = probes.run([*git, "rev-parse", "HEAD"])
    say("Pulling the latest code...")
    code, out = probes.run([*git, "pull", "--ff-only"], timeout=300)
    if code != 0:
        raise ConfigError("git pull failed (nothing was changed):\n" + out.strip()[-400:])
    _, after = probes.run([*git, "rev-parse", "HEAD"])
    if before.strip() == after.strip():
        say("Already up to date.")
    say("Reinstalling...")
    code, out = probes.run([sys.executable, "-m", "pip", "install", "--quiet", "-e", f"{project}[dev,modal]"], timeout=900)
    if code != 0:
        raise ConfigError("pip install failed:\n" + out.strip()[-400:])
    _, changed = probes.run([*git, "diff", "--name-only", before.strip(), after.strip()])
    names = set(changed.split())
    if "docker-compose.attendee.yml" in names and probes.which("docker"):
        say("Attendee changed: rebuilding it...")
        compose = ["docker", "compose", "-f", str(project / "docker-compose.attendee.yml")]
        for args in (["build"], ["run", "--rm", "app", "python", "manage.py", "migrate"]):
            code, out = probes.run([*compose, *args], timeout=1800)
            if code != 0:
                raise ConfigError(f"docker compose {args[0]} failed:\n" + out.strip()[-400:])
    if any(n.startswith("ui/") for n in names) and probes.which("npm") and (project / "ui").is_dir():
        say("The page changed: rebuilding it...")
        probes.run(["npm", "--prefix", str(project / "ui"), "install", "--silent"], timeout=900)
        probes.run(["npm", "--prefix", str(project / "ui"), "run", "build", "--silent"], timeout=900)
    say("Migrating your data...")
    code, out = probes.run([sys.executable, "-m", "saras.cli", "migrate"], timeout=120)  # the NEW code does it
    if code != 0:
        raise ConfigError("The data migration failed (your notes were not changed beyond it; a safety copy was saved):\n" + out.strip()[-400:])
    say("Updated. Your settings and notes were kept. If `saras daemon` is running, restart it (or log out and in).")
    return 0


# ---- backup / restore ----------------------------------------------------------------


def _consistent_copy(src: Path, dest: Path) -> None:
    """A snapshot of a SQLite file that is safe to take while Saras is using it."""
    a = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    b = sqlite3.connect(dest)
    try:
        a.backup(b)
    finally:
        b.close()
        a.close()


def default_backup_name() -> Path:
    return Path(f"saras-backup-{datetime.now():%Y-%m-%d}.zip")


def run_backup(settings: Settings, config: Path, out: Path | None = None) -> Path:
    out = Path(out) if out else default_backup_name()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    from ..speech.voice import voice_marker

    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps({"version": BACKUP_VERSION, "created": time.time(), "owner_name": settings.owner.name,
                                                "note": "Notes, settings and the voice-sample record. No keys, passwords or tokens."}))
        if Path(config).is_file():
            z.write(config, "saras.toml")
        if settings.notes_db.is_file():
            snap = out.parent / ".notes-snapshot.db"
            try:
                _consistent_copy(settings.notes_db, snap)
                z.write(snap, "notes.db")
            finally:
                snap.unlink(missing_ok=True)
        if voice_marker(settings).is_file():
            z.write(voice_marker(settings), "voice.json")
    tmp.replace(out)
    return out


def run_restore(settings: Settings, config: Path, archive: Path, force: bool = False) -> str:
    archive = Path(archive)
    if not archive.is_file():
        raise ConfigError(f"{archive} does not exist.")
    from ..speech.voice import voice_marker

    try:
        z = zipfile.ZipFile(archive)
    except zipfile.BadZipFile:
        raise ConfigError(f"{archive} is not a Saras backup (not a zip file).") from None
    with z:
        names = set(z.namelist())
        if "manifest.json" not in names:
            raise ConfigError(f"{archive} is not a Saras backup (no manifest).")
        try:
            version = int(json.loads(z.read("manifest.json")).get("version", 0))
        except (ValueError, TypeError):
            version = 0
        if version != BACKUP_VERSION:
            raise ConfigError(f"This backup is version {version}; this Saras reads version {BACKUP_VERSION}.")
        targets = {"saras.toml": Path(config), "notes.db": settings.notes_db, "voice.json": voice_marker(settings)}
        wanted = {n: t for n, t in targets.items() if n in names}  # nothing else in the archive is ever extracted
        clash = [str(t) for n, t in wanted.items() if t.exists()]
        if clash and not force:
            raise ConfigError("These already exist and would be overwritten:\n  " + "\n  ".join(clash)
                              + "\nUse `saras restore --force` to replace them (the old ones are kept next to them as .before-restore).")
        for n, t in wanted.items():
            t.parent.mkdir(parents=True, exist_ok=True)
            if t.exists():
                shutil.copy2(t, t.with_name(t.name + ".before-restore"))
            data = z.read(n)
            tmp = t.with_name(t.name + ".restoring")
            tmp.write_bytes(data)
            try:
                tmp.replace(t)
            except PermissionError:
                tmp.unlink(missing_ok=True)
                raise ConfigError(f"{t} is in use. Stop `saras daemon` (and any running `saras` command), then run the restore again.") from None
    return "Restored: " + ", ".join(sorted(wanted)) + ". Restart `saras daemon` if it is running. Keys and tokens are not in backups: your .env is as it was."
