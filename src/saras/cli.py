"""The `saras` command line."""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .control import ControlServer, NoCurrentCall, call_control
from .logs import log, setup_logging
from .meet import GoogleMeetAdapter
from .session import CallSession, format_caption
from .settings import ConfigError, Settings, load_settings
from .testcall import run_test_call
from .speech import gpu
from .speech.budget import BudgetExceeded
from .speech.client import SpeechError
from .auto.gcal import CalendarError
from .brain.llm import LLMError
from .work.github import GitHubError
from .speech.voice import ModalVolumeStore, VoiceSampleError, set_voice, voice_marker
from .types import JoinMode

COMPOSE_FILE = "docker-compose.attendee.yml"


ATTENDEE_ENV = Path(".env.attendee")


def _compose(*args: str) -> int:
    return subprocess.call(["docker", "compose", "-f", COMPOSE_FILE, *args])


def _attendee_migrate(tries: int = 6, wait_s: float = 5.0) -> bool:
    """Bring Attendee's database up to date (quick when nothing changed). Postgres may still be starting, so retry."""
    import time
    last = ""
    for attempt in range(tries):
        r = subprocess.run(["docker", "compose", "-f", COMPOSE_FILE, "run", "--rm", "app", "python", "manage.py", "migrate", "--noinput"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            return True
        last = (r.stderr or "") + (r.stdout or "")
        if "password authentication failed" in last:
            print("Attendee's database was created with different settings by an earlier version of Saras.\n"
                  "If you have not used Attendee yet, reset it and start again:\n"
                  f"  docker compose -f {COMPOSE_FILE} down -v\n  saras attendee up", file=sys.stderr)
            return False
        if attempt < tries - 1:
            time.sleep(wait_s)  # usually Postgres still starting
    print("Could not set up Attendee's database:\n" + "\n".join(last.strip().splitlines()[-15:]), file=sys.stderr)
    return False


def _attendee_up() -> int:
    """Start Attendee. The first time (no secrets file yet, e.g. setup stopped early) it also builds the
    images, creates .env.attendee and sets up the database, so this one command is always enough."""
    if not Path(COMPOSE_FILE).exists():
        print(f"Run this from the saras-ai folder ({COMPOSE_FILE} not found here).", file=sys.stderr)
        return 1
    if not ATTENDEE_ENV.exists() or ATTENDEE_ENV.stat().st_size == 0:
        print("First start: preparing Attendee. This takes a few minutes, once.")
        ATTENDEE_ENV.touch()  # so older Docker Compose versions, which insist the file exists, can run
        if _compose("build"):
            return 1
        made = subprocess.run(["docker", "compose", "-f", COMPOSE_FILE, "run", "--rm", "--no-deps", "app", "python", "init_env.py"],
                              capture_output=True, text=True)
        if made.returncode or "=" not in made.stdout:
            ATTENDEE_ENV.write_text("", encoding="utf-8")
            print("Could not create Attendee's secrets (.env.attendee):\n" + (made.stderr or made.stdout), file=sys.stderr)
            return 1
        ATTENDEE_ENV.write_text(made.stdout.strip() + "\n", encoding="utf-8")
        try:
            ATTENDEE_ENV.chmod(0o600)
        except OSError:
            pass
    if _compose("up", "-d", "postgres", "redis"):
        return 1
    if not _attendee_migrate():
        return 1
    code = _compose("up", "-d")
    if code == 0:
        print("Attendee is running at http://localhost:8000")
        _ensure_attendee_key()
    return code


_MAKE_KEY = """
from accounts.models import Organization
from bots.models import Project, ApiKey
org = Organization.objects.filter(name="Saras").first() or Organization.objects.create(name="Saras")
proj = Project.objects.filter(organization=org, name="Saras").first() or Project.objects.create(organization=org, name="Saras")
_, key = ApiKey.create(project=proj, name="saras")
print("SARAS_ATTENDEE_KEY=" + key)
"""


def _env_value(path: Path, key: str) -> str:
    if not path.is_file():
        return ""
    for ln in path.read_text(encoding="utf-8").splitlines():
        k, _, v = ln.strip().partition("=")
        if k.strip() == key and not ln.strip().startswith("#"):
            return v.strip().strip('"').strip("'")
    return ""


def _ensure_attendee_key(env_file: Path = Path(".env"), tries: int = 10, wait_s: float = 3.0) -> bool:
    """No ATTENDEE_API_KEY yet? Make one inside Attendee and save it to .env: no sign-up or email needed."""
    import time

    from .local.envfile import set_env

    if os.environ.get("ATTENDEE_API_KEY") or _env_value(env_file, "ATTENDEE_API_KEY"):
        return True
    for _ in range(tries):  # the app container may still be starting
        r = subprocess.run(["docker", "compose", "-f", COMPOSE_FILE, "exec", "-T", "app", "python", "manage.py", "shell",
                            "-c", _MAKE_KEY], capture_output=True, text=True)
        key = next((ln.split("=", 1)[1].strip() for ln in r.stdout.splitlines() if ln.startswith("SARAS_ATTENDEE_KEY=")), "")
        if key:
            set_env(env_file, "ATTENDEE_API_KEY", key)
            print("Created an Attendee API key for Saras and saved it in .env (ATTENDEE_API_KEY).")
            return True
        time.sleep(wait_s)
    print("Could not create an Attendee API key by itself; make one at http://localhost:8000 (docs/attendee.md).",
          file=sys.stderr)
    return False


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="saras", description="An AI stand-in that joins your meetings.")
    p.add_argument("--config", help="path to saras.toml (default: ./saras.toml or $SARAS_CONFIG)")
    sub = p.add_subparsers(dest="command", required=True)

    att = sub.add_parser("attendee", help="manage the local Attendee stack")
    att.add_argument("action", choices=["up", "down"])

    j = sub.add_parser("join", help="join a Google Meet call and stream captions")
    j.add_argument("url")
    j.add_argument("--guest", action="store_true", help="join by name and wait to be admitted")

    s = sub.add_parser("say", help="play a WAV into the current call")
    s.add_argument("wav", type=Path)

    sub.add_parser("leave", help="leave the current call")
    sub.add_parser("pause", help="Saras stops speaking and recording but stays in the meeting")
    sub.add_parser("resume", help="Saras speaks and records again after a pause")
    sub.add_parser("stop-notes", help="Saras stops recording and keeping a transcript for the rest of the meeting")

    t = sub.add_parser("test-call", help="join, record, play a WAV, leave")
    t.add_argument("url")
    t.add_argument("--guest", action="store_true")
    t.add_argument("--seconds", type=float, default=30, help="seconds of meeting audio to record")
    t.add_argument("--wav", type=Path, help="WAV to play into the call (default: a short beep)")
    t.add_argument("--out", type=Path, help="where to write the recording")

    sub.add_parser("warm", help="start the speech GPU on Modal (about 3 minutes before a meeting)")
    sub.add_parser("cool", help="stop the speech GPU at once")
    sub.add_parser("usage", help="show this month's estimated GPU spend")

    v = sub.add_parser("voice", help="set up and test your cloned voice")
    vsub = v.add_subparsers(dest="voice_command", required=True)
    vs = vsub.add_parser("set", help="check a recording of your voice and upload it to the private Modal volume")
    vs.add_argument("file", type=Path)
    vt = vsub.add_parser("test", help="speak some text in your cloned voice and play it here")
    vt.add_argument("text")
    vt.add_argument("--local", action="store_true", help="laptop mode: Kokoro's generic voice, no Modal")
    vt.add_argument("--out", type=Path, help="where to write the WAV (default: a temporary file)")

    e = sub.add_parser("echo-call", help="join, print what each speaker says, repeat on 'Saras, repeat that'")
    e.add_argument("url")
    e.add_argument("--guest", action="store_true")
    e.add_argument("--local", action="store_true", help="laptop mode: faster-whisper small + Kokoro, no Modal")

    a = sub.add_parser("attend", help="join and take part in the meeting: give the update, answer, defer")
    a.add_argument("url")
    a.add_argument("--guest", action="store_true")
    a.add_argument("--update", type=Path, default=Path("update.md"), help="the update to give (default: update.md)")
    a.add_argument("--local", action="store_true", help="laptop mode: faster-whisper small + Kokoro, no Modal")
    a.add_argument("--speak-anyway", action="store_true",
                   help="for testing: Saras speaks even though you are in the meeting (normally it only takes notes)")

    dm = sub.add_parser("demo", help="a scripted 1-2 minute standup: pretend teammates join as bots and Saras answers for real")
    dm.add_argument("url", nargs="?", help="the Google Meet link (not needed with --rehearse)")
    dm.add_argument("--rehearse", action="store_true",
                    help="practise the whole script in a simulated meeting with the real brain (no Meet, GPU or bots)")
    dm.add_argument("--skip-checks", action="store_true", help="do not check Gemini, Attendee and the GPU first")
    dm.add_argument("--script", type=Path, default=Path("demo/standup.toml"), help="the script (default: demo/standup.toml)")
    dm.add_argument("--update", type=Path, default=Path("update.md"), help="the update Saras gives (default: update.md)")
    dm.add_argument("--signed-in", dest="guest", action="store_false", help="Saras joins signed in instead of as a guest")

    ch = sub.add_parser("chat", help="type lines of a pretend standup and see Saras's answers (Gemini only: no meeting, GPU or voice)")
    ch.add_argument("--update", type=Path, default=Path("update.md"), help="the update to use (default: update.md)")

    rp = sub.add_parser("repos", help="the GitHub repos Saras may read (nothing else is ever read)")
    rsub = rp.add_subparsers(dest="repos_command", required=True)
    for name in ("add", "remove"):
        rsub.add_parser(name).add_argument("repo", help="owner/name")
    rsub.add_parser("list")

    n = sub.add_parser("note", help="add a note (context or wishes for meetings); --blocker keeps it active until cleared")
    n.add_argument("text", nargs="?", help="the note")
    n.add_argument("--blocker", action="store_true", help="mark as a blocker")
    n.add_argument("--clear", type=int, metavar="ID", help="clear a blocker note")
    ns = sub.add_parser("notes", help="list notes")
    ns.add_argument("--days", type=int, default=14)

    pr = sub.add_parser("prepare", help="write the Yesterday / Today / Blockers update to update.md")
    pr.add_argument("--for", dest="for_time", metavar="TIME", help="meeting time (HH:MM): wait and prepare an hour before it")
    pr.add_argument("--out", type=Path, help="where to write the update (default: update.md)")
    pr.add_argument("--force", action="store_true", help="overwrite update.md even if you edited it")
    bf = sub.add_parser("briefing", help="the email briefing: print it, or send it again")
    bsub = bf.add_subparsers(dest="briefing_command", required=True)
    for name, h in (("show", "print the briefing for a meeting"), ("resend", "send the saved briefing again")):
        x = bsub.add_parser(name, help=h)
        x.add_argument("meeting", nargs="?", default="latest", help="meeting id (the record's file name), a prefix, or 'latest'")
    ev = sub.add_parser("eval", help="measure how Saras behaves on scripted standups; `saras eval capture <meeting>` makes a scenario from a real one")
    ev.add_argument("rest", nargs="*", metavar="capture MEETING", help="`capture <meeting>`: turn a kept meeting into a scenario draft (needs eval_capture on)")
    ev.add_argument("--fake", action="store_true", help="free run with a scripted fake LLM (what CI runs)")
    ev.add_argument("--audio", action="store_true", help="voice the speakers and run the full pipeline (uses Modal GPU time)")
    ev.add_argument("--local", action="store_true", help="with --audio: laptop speech models instead of Modal")
    ev.add_argument("--only", action="append", help="only scenarios whose name contains this (repeatable)")
    ev.add_argument("--min-accuracy", type=float, default=0.85, help="real runs fail below this action accuracy (default 0.85)")
    ev.add_argument("--scenarios", type=Path, default=Path("evals/scenarios"))
    ev.add_argument("--reports", type=Path, default=Path("evals/reports"))
    ev.add_argument("--captured-dir", type=Path, default=Path("evals/captured"))
    sub.add_parser("context", help="print the work context the brain will see")

    d = sub.add_parser("daemon", help="run on its own: read Saras's calendar, prepare, join, take part, leave and send each briefing")
    d.add_argument("--local", action="store_true", help="laptop mode: faster-whisper small + Kokoro, no Modal")
    sub.add_parser("upcoming", help="the meetings Saras will attend (and the ones it skipped, with why)")
    sc = sub.add_parser("schedule", help="add a one-off Google Meet meeting without an invite")
    sc.add_argument("url")
    sc.add_argument("time", help="HH:MM (next time it is that) or YYYY-MM-DDTHH:MM, in your time zone")
    sc.add_argument("--minutes", type=float, default=60, help="how long the meeting is (default 60)")
    sk = sub.add_parser("skip", help="do not attend one meeting")
    sk.add_argument("meeting", help="the code from `saras upcoming`, part of the title, or `next`")
    cal = sub.add_parser("calendar", help="Saras's Google Calendar")
    cal.add_argument("calendar_command", choices=["connect"], help="connect: sign in as Saras's Google account (once)")
    sub.add_parser("doctor", help="check every part of your setup and say how to fix what is wrong")
    ini = sub.add_parser("init", help="the first-run wizard: your details and accounts, one step at a time, each checked as you enter it")
    ini.add_argument("--only", metavar="STEP", help="run one step again (name, from `saras init --list`)")
    ini.add_argument("--list", action="store_true", help="list the steps and which are done")
    ini.add_argument("--redo", action="store_true", help="ask every step again, even the ones already done")
    sv = sub.add_parser("service", help="start Saras when you log in")
    sv.add_argument("service_command", choices=["install", "uninstall", "status"])
    sub.add_parser("update", help="pull the latest code, reinstall and migrate; your settings and notes are kept")
    sub.add_parser("migrate", help="bring your local data up to date (`saras update` runs it)")
    bk = sub.add_parser("backup", help="save your notes, settings and voice-sample record to one file (no secrets)")
    bk.add_argument("file", nargs="?", type=Path, help="where to write it (default: saras-backup-<date>.zip)")
    rs = sub.add_parser("restore", help="put a backup back")
    rs.add_argument("file", type=Path)
    rs.add_argument("--force", action="store_true", help="overwrite notes and settings that already exist")
    return p


def make_speech(settings: Settings, local: bool):
    """The SpeechService to use: laptop models with --local, otherwise the Modal app."""
    if local:
        from .speech.local import LocalSpeechService

        svc = LocalSpeechService()
        svc.languages = settings.languages
        return svc
    from .speech.budget import UsageLog
    from .speech.client import ModalSpeechService

    usage = UsageLog.for_settings(settings)
    svc = ModalSpeechService(gpu.saved_url(settings), settings.speech_secret, on_activity=usage.activity)
    svc.languages = settings.languages
    return svc


async def _echo_call(settings: Settings, args) -> int:
    from .speech.echo import run_echo_call

    speech = make_speech(settings, args.local)
    adapter = GoogleMeetAdapter(settings)
    mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
    try:
        await run_echo_call(settings, adapter, speech, args.url, mode)
    finally:
        await adapter.client.close()
    return 0


async def attend_url(settings: Settings, url: str, mode: JoinMode, update_path: Path, local: bool, title: str = "",
                     signals: bool = True, on_start=None, force_notetaker: bool = False, speak_anyway: bool = False):
    """Join `url`, take part, leave, and send the briefing. Used by `saras attend` and by the daemon."""
    if settings.owner.name.strip() == "Your Name":
        raise ConfigError("saras.toml is still the example (owner \"Your Name\"). Put your own saras.toml here "
                          "(copy it from your other computer), or run `saras init --only you`.")
    from .brain.attend import Attend, read_text
    from .brain.llm import GeminiLLM

    from .work.prepare import work_context
    from .work.update import clear_cancel, spoken_update

    if not update_path.is_file():
        print(f"saras: no update at {update_path}; Saras will have nothing to report (write one, or pass --update).", file=sys.stderr)
    llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)
    store, reader = _work_sources(settings)
    try:
        context = await work_context(settings, reader, store)  # rebuilt now, as Saras joins
    finally:
        store.close()
        if reader is not None and hasattr(reader.fetch, "close"):
            await reader.fetch.close()
    adapter = GoogleMeetAdapter(settings)
    attend = Attend(adapter, make_speech(settings, local), llm, settings, spoken_update(update_path), "", context,
                    presence_settle_s=2.0, title=title, force_notetaker=force_notetaker,
                    speak_anyway=speak_anyway)
    if on_start:
        on_start(attend)
    watching = asyncio.create_task(_watch_changes(settings, attend, update_path))
    control = ControlServer(attend.session, settings, live=attend.live)  # `saras pause`, `resume`, `stop-notes`, `leave`
    await control.start(url)
    if signals:
        loop = asyncio.get_running_loop()
        _on_stop(loop, lambda: asyncio.ensure_future(attend.session.close("interrupted")))
    try:
        await attend.run(url, mode)
    except asyncio.CancelledError:  # Ctrl-C on Windows, or the daemon stopping: still leave the call properly
        await asyncio.shield(attend.session.close("interrupted"))
        raise
    finally:
        watching.cancel()
        await control.stop()
        await adapter.client.close()
        clear_cancel(update_path)  # a cancelled update applied to this meeting only
    if not attend.session.joined.is_set():
        print("Saras never got into the meeting, so there is no briefing to send.")
        return attend
    await _send_briefing(settings, attend.record_path)
    return attend


def _mtimes(paths) -> tuple:
    out = []
    for p in paths:
        try:
            out.append(Path(p).stat().st_mtime_ns)
        except OSError:
            out.append(0)
    return tuple(out)


async def _watch_changes(settings: Settings, attend, update_path: Path, every_s: float = 3.0) -> None:
    """While in the meeting: pick up a new update.md (`saras prepare`, an edit) or new notes (`saras note`)."""
    from .work.prepare import work_context
    from .work.update import spoken_update

    db = Path(settings.notes_db)
    notes_files = [db, db.with_name(db.name + "-wal")]
    upd_files = [update_path, update_path.with_name(update_path.name + ".cancelled")]
    seen_upd, seen_notes = _mtimes(upd_files), _mtimes(notes_files)
    while True:
        await asyncio.sleep(every_s)
        try:
            now_upd, now_notes = _mtimes(upd_files), _mtimes(notes_files)
            if now_upd != seen_upd:
                seen_upd = now_upd
                attend.refresh(update=spoken_update(update_path))
            if now_notes != seen_notes:
                seen_notes = now_notes
                store, reader = _work_sources(settings)
                try:
                    attend.refresh(context=await work_context(settings, reader, store))
                finally:
                    store.close()
                    await _close_reader(reader)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never break the meeting over this
            log.warning("could not reload the update or notes: %s", e)


async def _attend(settings: Settings, args) -> int:
    mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
    attend = await attend_url(settings, args.url, mode, args.update, args.local,
                              speak_anyway=getattr(args, "speak_anyway", False))
    record = attend.record
    lat = sorted(x.latency_s for x in record.said if x.latency_s is not None)
    print(f"Left: {record.end_reason}. Saras spoke {len(record.said)} times, deferred {len(record.deferred)}, "
          f"was interrupted {record.interruptions} times. Cost ~${record.cost.get('usd', 0):.4f}"
          + (f", median reply latency {lat[len(lat) // 2]:.2f}s" if lat else "") + f".\nRecord: {attend.record_path}")
    return 1 if attend.session.failure else 0


async def _chat(settings: Settings, args) -> int:
    from .brain.llm import GeminiLLM
    from .brain.textchat import run_chat
    from .work.prepare import work_context
    from .work.update import spoken_update

    store, reader = _work_sources(settings)
    try:
        context = await work_context(settings, reader, store)
    finally:
        store.close()
        await _close_reader(reader)

    async def read_line():
        try:
            return await asyncio.to_thread(input, "> ")
        except EOFError:
            return None

    llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)
    try:
        await run_chat(settings, llm, spoken_update(args.update), context, read_line, print)
    finally:
        await llm.close()
    return 0


async def _send_briefing(settings: Settings, record_path: Path | None) -> None:
    """The end of `saras attend`: build, save and email the briefing. A failure here never loses the meeting record."""
    from .brain.llm import GeminiLLM
    from .briefing.service import deliver

    if record_path is None:
        return
    llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)
    try:
        saved = await deliver(settings, record_path, llm)
    except Exception as e:  # the record stays on disk; `saras briefing resend` retries
        print(f"saras: the briefing could not be built ({type(e).__name__}: {e}). The meeting record is kept at {record_path}; "
              "retry with: saras briefing show latest", file=sys.stderr)
        return
    finally:
        await llm.close()
    print(f"Briefing {'sent to ' + settings.briefing_recipient if saved.sent else 'saved but NOT sent'}: {saved.dir}"
          + ("" if saved.sent else f"\nSend it later with: saras briefing resend {saved.id}"))


async def _briefing(settings: Settings, args) -> int:
    from .brain.llm import GeminiLLM
    from .briefing import outbox
    from .briefing.service import ensure_briefing, resolve, send_saved

    llm = None
    mid = resolve(settings, args.meeting)
    if outbox.load(settings, mid) is None:
        llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)  # built from the record first
    try:
        saved = await ensure_briefing(settings, mid, llm)
    finally:
        if llm:
            await llm.close()
    if args.briefing_command == "show":
        print(f"Subject: {saved.subject}\n\n{saved.text}\nTranscript: {saved.dir / 'transcript.txt'}")
        return 0
    settings.require_mail()
    if await send_saved(settings, saved):
        print(f"Briefing sent to {settings.briefing_recipient}.")
        return 0
    print(f"saras: could not send the briefing ({saved.status.get('last_error')}). It is saved in {saved.dir}; run this again later.", file=sys.stderr)
    return 1


def _work_sources(settings: Settings):
    """The notes store, and a GitHub reader when a token and repos are set up (otherwise None)."""
    from .work.github import new_reader_sync
    from .work.notes import NotesStore

    store = NotesStore(settings.notes_db)
    reader = new_reader_sync(settings) if settings.github_token and settings.github_repos else None
    return store, reader


async def _close_reader(reader) -> None:
    if reader is not None and hasattr(reader.fetch, "close"):
        await reader.fetch.close()


async def _prepare(settings: Settings, args) -> int:
    from .work.prepare import local_now, parse_for, prepare, prepare_for
    from .brain.llm import GeminiLLM

    llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)
    store, reader = _work_sources(settings)
    try:
        kw = {"path": args.out, "force": args.force}
        if args.for_time:
            meeting = parse_for(args.for_time, local_now(settings.owner.time_zone))
            res = await prepare_for(settings, reader, store, llm, meeting, **kw)
        else:
            res = await prepare(settings, reader, store, llm, **kw)
    finally:
        store.close()
        await _close_reader(reader)
        await llm.close()
    if res.kept_edit:
        print(f"{res.path} has your edits, so it was left as it is (use --force to rewrite it).")
    else:
        print(f"Wrote {res.path}")
        if not res.github_ok:
            print("GitHub could not be reached, so the update uses your notes only.")
    print("\n" + res.text)
    return 0


async def _context(settings: Settings) -> int:
    from .work.prepare import work_context

    store, reader = _work_sources(settings)
    try:
        print(await work_context(settings, reader, store))
    finally:
        store.close()
        await _close_reader(reader)
    return 0


def _notes_command(settings: Settings, args) -> int:
    from .work.notes import NotesStore
    from .work.window import local_now

    store = NotesStore(settings.notes_db)
    try:
        if args.command == "note":
            if args.clear is not None:
                n = store.clear(args.clear)
                print(f"Cleared blocker {n.id}: {n.text}")
            else:
                if not args.text:
                    raise ValueError("Write the note text, e.g. saras note \"deploy is waiting on infra\".")
                n = store.add(args.text, args.blocker)
                print(f"Saved {'blocker ' if n.blocker else 'note '}{n.id}.")
            return 0
        tz = local_now(settings.owner.time_zone).tzinfo
        for n in store.recent(args.days):
            flag = " [blocker" + (", cleared]" if n.cleared else ", active]") if n.blocker else ""
            print(f"{n.id:>4}  {n.created.astimezone(tz):%Y-%m-%d %H:%M}{flag}  {n.text}")
        return 0
    finally:
        store.close()


async def _voice_test(settings: Settings, args) -> int:
    from .speech.playback import play_wav
    from .wav import write_wav

    speech = make_speech(settings, args.local)
    try:
        pcm = b"".join([c async for c in speech.speak(args.text)])
    finally:
        await speech.close()
    out = args.out or Path(tempfile.mkdtemp(prefix="saras-voice-")) / "test.wav"
    write_wav(out, pcm)
    print(f"Wrote {out}")
    if not play_wav(out):
        print("No audio player found (afplay, ffplay or aplay); open the file yourself.")
    return 0


async def _start_page(settings: Settings, store, runner, args):
    """The local page (Story 7), served from the daemon on 127.0.0.1. A busy port is a warning, not a stop."""
    from .speech.voice import ModalVolumeStore
    from .web.app import WebContext
    from .web.server import WebServer

    ctx = WebContext(settings, store, Path(args.config or os.environ.get("SARAS_CONFIG") or "saras.toml"),
                     live=lambda: runner.live, voice_store=lambda: ModalVolumeStore(settings),
                     speech=lambda: make_speech(settings, args.local),
                     regenerate=runner.regenerate if settings.gemini_api_key else None)
    web = WebServer(ctx, settings.ui_port)
    try:
        await web.start()
    except (OSError, RuntimeError, SystemExit) as e:
        print(f"saras: the page could not start on port {settings.ui_port} ({e}); change [ui] port in saras.toml. Meetings still run.", file=sys.stderr)
        return None
    return web


async def _daemon(settings: Settings, args) -> int:
    from .auto.daemon import Daemon
    from .auto.gcal import GoogleCalendar
    from .auto.notices import make_notifier
    from .auto.runner import RealRunner
    from .auto.store import JobStore

    settings.require_api_key()
    settings.require_gemini_key()
    api = None
    if settings.google_client_file:
        api = GoogleCalendar(settings)
    else:
        print("saras: SARAS_GOOGLE_CLIENT_FILE is not set, so the calendar is not read; only meetings added with `saras schedule` will be attended.", file=sys.stderr)
    if not (settings.gmail_address and settings.gmail_app_password):
        print("saras: Gmail is not set up (see OWNER-SETUP.md, C6): briefings and skip notices cannot be emailed.", file=sys.stderr)
    store = JobStore(settings.jobs_db)
    runner = RealRunner(settings, args.local)
    from .local.awake import make_keep_awake

    daemon = Daemon(settings, store, api, runner, notify=make_notifier(settings), awake=make_keep_awake())
    web = await _start_page(settings, store, runner, args)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    _on_stop(loop, stop.set)
    if web is not None:
        print(f"Your page: http://localhost:{web.port}  (this computer only)")
    print("Saras is running. It reads its calendar every "
          f"{settings.calendar_poll_minutes:g} minutes and attends the meetings it is invited to. Ctrl-C to stop.")
    try:
        await daemon.run(stop)
    finally:
        if web is not None:
            await web.stop()
        if api is not None:
            await api.close()
        store.close()
    return 0


def _auto_command(settings: Settings, args) -> int:
    from .auto import commands
    from .auto.model import SKIPPED
    from .auto.store import JobStore
    from .work.window import local_now

    store = JobStore(settings.jobs_db)
    try:
        now = local_now(settings.owner.time_zone)
        if args.command == "upcoming":
            lines = commands.upcoming_lines(settings, store, now.timestamp())
            print("\n".join(lines) if lines else "No meetings are scheduled. Invite Saras's Google account to one, or: saras schedule <meet-url> <time>")
        elif args.command == "schedule":
            m = commands.schedule_meeting(settings, store, args.url, args.time, now, args.minutes)
            if m.state == SKIPPED:
                print(f"Added {m.when(settings.owner.time_zone)}, but it will be skipped: {m.reason}")
            else:
                print(f"Scheduled {m.url} for {m.when(settings.owner.time_zone)} ({settings.owner.time_zone}). "
                      "The update is prepared an hour before; keep `saras daemon` running.")
        else:
            m = commands.skip_meeting(store, args.meeting, now.timestamp())
            print(f"Saras will not attend {m.title!r} ({m.when(settings.owner.time_zone)}).")
        return 0
    finally:
        store.close()


async def _join(settings: Settings, url: str, mode: JoinMode) -> int:
    adapter = GoogleMeetAdapter(settings)
    session = CallSession(adapter, settings, on_caption=lambda c: print(format_caption(c), flush=True))
    control = ControlServer(session, settings)
    loop = asyncio.get_running_loop()
    _on_stop(loop, lambda: asyncio.ensure_future(session.close("interrupted")))
    try:
        await session.start(url, mode)
        await control.start(url, adapter.bot_id)
        print(f"Joining {url} as {settings.owner.bot_display_name} ({mode.value}). Ctrl-C or `saras leave` to leave.")
        reason = await session.wait_closed()
        print(f"Left: {reason}")
        return 1 if session.failure else 0
    except asyncio.CancelledError:  # Ctrl-C on Windows: still leave the call properly
        await asyncio.shield(session.close("interrupted"))
        raise
    finally:
        await control.stop()
        await adapter.client.close()


async def _test_call(settings: Settings, args) -> int:
    adapter = GoogleMeetAdapter(settings)
    mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
    try:
        res = await run_test_call(settings, adapter, args.url, mode, args.seconds, args.wav, args.out)
    finally:
        await adapter.client.close()
    print(f"Done: {res.recorded_seconds:.1f}s recorded, {res.captions} captions, played {res.spoke_seconds:.1f}s.")
    return 0


def _safe_console() -> None:
    """Never crash on a character the console can't show (Windows consoles default to cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def _on_stop(loop: asyncio.AbstractEventLoop, callback) -> None:
    """Run `callback` on Ctrl-C or SIGTERM. Windows' event loop has no signal handlers:
    there Ctrl-C cancels the running command instead, and each command leaves its call when cancelled."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, callback)
        except (NotImplementedError, RuntimeError, ValueError):
            return


def main(argv: list[str] | None = None) -> int:
    _safe_console()
    try:
        return _main(argv)
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "attendee":
        return _attendee_up() if args.action == "up" else _compose("down")
    try:
        if args.command in ("doctor", "init", "service", "update", "migrate", "backup", "restore"):
            from .local.cli import run_local_command

            return run_local_command(args)
        if args.command == "eval":
            from .evals.cli import run_eval

            return asyncio.run(run_eval(args))
        settings = load_settings(args.config)
        setup_logging(settings.secrets)
        if args.command == "say":
            res = asyncio.run(call_control(settings, "POST", "/say", {"path": str(args.wav.resolve())}))
            print(f"Played {res['seconds']:.1f}s into the call.")
            return 0
        if args.command == "usage":
            print(gpu.format_usage(settings))
            return 0
        if args.command == "cool":
            asyncio.run(gpu.cool(settings))
            print("GPU container stopped.")
            return 0
        if args.command == "warm":
            url = asyncio.run(gpu.warm(settings))
            print(f"GPU is warm ({settings.gpu}). It scales to zero {settings.gpu_idle_seconds // 60} minutes after the last request, or run `saras cool`.\n{gpu.format_usage(settings)}")
            return 0
        if args.command == "voice":
            if args.voice_command == "set":
                r = set_voice(args.file, ModalVolumeStore(settings), voice_marker(settings))
                print(f"Voice sample accepted ({r.seconds:.0f}s, {r.rms_dbfs:.0f} dBFS) and stored in the private Modal volume '{settings.voice_volume}'.")
                return 0
            return asyncio.run(_voice_test(settings, args))
        if args.command == "repos":
            from .work.repos import add_repo, config_file, read_repos, remove_repo

            cfg = config_file(args.config)
            if args.repos_command == "add":
                repos = add_repo(cfg, args.repo)
            elif args.repos_command == "remove":
                repos = remove_repo(cfg, args.repo)
            else:
                repos = read_repos(cfg)
            print("\n".join(repos) if repos else "No repos chosen yet. Add one with: saras repos add owner/name")
            return 0
        if args.command in ("note", "notes"):
            return _notes_command(settings, args)
        if args.command == "briefing":
            return asyncio.run(_briefing(settings, args))
        if args.command == "context":
            return asyncio.run(_context(settings))
        if args.command in ("upcoming", "schedule", "skip"):
            return _auto_command(settings, args)
        if args.command == "calendar":
            from .auto import gcal

            asyncio.run(gcal.connect(settings))
            print("Saras is connected to Google Calendar. Invite Saras's account to a meeting, then run: saras daemon")
            return 0
        if args.command == "prepare":
            return asyncio.run(_prepare(settings, args))
        if args.command in ("pause", "resume", "stop-notes"):
            asyncio.run(call_control(settings, "POST", f"/{args.command}"))
            print({"pause": "Paused: Saras is not speaking or recording.", "resume": "Resumed.",
                   "stop-notes": "Notes stopped for the rest of the meeting."}[args.command])
            return 0
        if args.command == "leave":
            asyncio.run(call_control(settings, "POST", "/leave"))
            print("Leaving the call.")
            return 0
        if args.command == "daemon":
            return asyncio.run(_daemon(settings, args))
        if args.command == "chat":  # no meeting: Attendee is not needed
            return asyncio.run(_chat(settings, args))
        if args.command == "demo":  # checks Attendee itself, with a plain message
            from .demo import main_demo

            return main_demo(settings, args)
        settings.require_api_key()
        if args.command == "attend":
            return asyncio.run(_attend(settings, args))
        if args.command == "echo-call":
            return asyncio.run(_echo_call(settings, args))
        mode = JoinMode.GUEST if args.guest else JoinMode.SIGNED_IN
        if args.command == "join":
            return asyncio.run(_join(settings, args.url, mode))
        if args.command == "test-call":
            return asyncio.run(_test_call(settings, args))
    except (ConfigError, NoCurrentCall, BudgetExceeded, SpeechError, LLMError, GitHubError, CalendarError, VoiceSampleError, gpu.ModalError, ValueError, RuntimeError, TimeoutError) as e:
        print(f"saras: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
