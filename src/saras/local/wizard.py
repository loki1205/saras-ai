"""`saras init`: the first-run wizard.

One step at a time, each with a link and a one-line reason. Every answer is checked as it is entered (a real test call to the
service), a step can be skipped and finished later, and progress is kept so the wizard resumes where the owner left off."""

from __future__ import annotations

import asyncio
import getpass
import json
import secrets as pysecrets
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..settings import ConfigError, Settings, load_settings
from ..work.config_edit import set_value
from ..work.repos import add_repo, normalise, read_repos, write_repos
from . import checks
from .checks import FAIL, OK, WARN, Ctx, Result
from ..speech.voice import voice_marker
from .envfile import set_env
from .probes import Probes



AUDIO_SUFFIXES = (".wav", ".mp3", ".m4a", ".flac", ".ogg")


def _typed_path(text: str) -> Path:
    """A path as typed or dragged into a terminal: surrounding quotes removed, `\\ ` (an escaped space,
    which macOS and Linux terminals add when a file is dragged in) turned back into a space, ~ expanded."""
    t = text.strip().strip('"\'')
    if "\\ " in t or "\\(" in t or "\\)" in t:
        t = t.replace("\\ ", " ").replace("\\(", "(").replace("\\)", ")")
    return Path(t).expanduser()


class IO:
    """Talking to the owner. Tests use a scripted one."""

    def say(self, text: str = "") -> None:
        print(text)

    def ask(self, prompt: str, default: str = "", secret: bool = False) -> str:
        shown = f" [{default}]" if default and not secret else ""
        try:
            answer = (getpass.getpass if secret else input)(f"{prompt}{shown}: ")
        except EOFError:
            return "skip"
        return answer.strip() or default

    def confirm(self, prompt: str, default: bool = True) -> bool:
        a = self.ask(f"{prompt} ({'Y/n' if default else 'y/N'})").lower()
        return default if not a else a.startswith("y")


def _connect_calendar(settings: Settings) -> None:
    from ..auto import gcal

    asyncio.run(gcal.connect(settings))


@dataclass
class Hooks:
    """What the wizard does outside Saras. Tests replace these."""

    calendar_connect: Callable[[Settings], None] = _connect_calendar
    voice_upload: Callable[[Settings, Path], object] = None  # set in run_init
    service_install: Callable[[], str] = None


@dataclass
class Step:
    key: str
    title: str


STEPS = [
    Step("you", "You: your name, how you appear in meetings, email and time zone"),
    Step("attendee", "Attendee: the program that joins meetings"),
    Step("google", "Saras's Google account: sign-in for Meet and the calendar"),
    Step("gmail", "Saras's Gmail: sends your briefings"),
    Step("gemini", "Gemini: the thinking"),
    Step("modal", "Modal: speech and your cloned voice (GPU)"),
    Step("github", "GitHub: your work activity"),
    Step("voice", "Your voice sample"),
    Step("service", "Start Saras when you log in"),
]
KEYS = [s.key for s in STEPS]


def progress_file(settings: Settings) -> Path:
    return settings.state_dir / "init-progress.json"


def load_progress(settings: Settings) -> dict:
    try:
        d = json.loads(progress_file(settings).read_text(encoding="utf-8"))
        return {"done": list(d.get("done", [])), "skipped": list(d.get("skipped", []))}
    except (OSError, ValueError):
        return {"done": [], "skipped": []}


def save_progress(settings: Settings, p: dict) -> None:
    f = progress_file(settings)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(p), encoding="utf-8")


class Wizard:
    def __init__(self, io: IO, probes: Probes, config: Path, project: Path, hooks: Hooks | None = None, env_file: Path | None = None):
        self.io, self.probes, self.config, self.project = io, probes, config, project
        self.env_file = env_file or config.parent / ".env"
        self.hooks = hooks or Hooks()
        self.ctx_extra: dict = {}

    # ---- files ---------------------------------------------------------------------
    def prepare_files(self) -> None:
        for target, example in ((self.config, "saras.example.toml"), (self.env_file, ".env.example")):
            if not target.is_file():
                src = self.project / example
                if not src.is_file():
                    raise ConfigError(f"{target} is missing and so is {example}. Run setup.sh / setup.ps1 from the Saras folder first.")
                shutil.copyfile(src, target)

    def settings(self) -> Settings:
        return load_settings(self.config, env_file=self.env_file)

    def ctx(self) -> Ctx:
        return Ctx(self.settings(), self.probes, config_path=self.config, project_dir=self.project, **self.ctx_extra)

    def check(self, fn) -> Result:
        return asyncio.run(fn(self.ctx()))

    # ---- helpers -------------------------------------------------------------------
    def secret(self, name: str, label: str, current: str) -> str | None:
        """Ask for a secret. Enter keeps the current one; nothing and no current one means skip. Returns the new value or None."""
        hint = " (already set: Enter keeps it)" if current else " (Enter to skip for now)"
        v = self.io.ask(f"{label}{hint}", secret=True)
        if v.lower() == "skip" or not v:
            return None
        set_env(self.env_file, name, v)
        return v

    def text(self, label: str, default: str = "") -> str:
        return self.io.ask(label, default)

    # ---- the steps: each returns a Result, or None when skipped -----------------------
    def step_you(self) -> Result | None:
        s = self.settings()
        io = self.io
        io.say("Saras speaks for you, so it needs to know who you are. This is only stored in saras.toml on this computer.")
        name = self.text("Your name", "" if s.owner.name in checks.PLACEHOLDER_NAMES else s.owner.name)
        if not name or name.lower() == "skip":
            return None
        shown = [n for n in s.owner.display_names if n not in ("Your Name", "Nickname")] or [name]
        names = self.text("Names people call you in meetings, comma separated (Saras only takes notes when one of them is in the call)", ", ".join(shown))
        email = self.text("Your email (briefings go here)", "" if s.owner.email in checks.PLACEHOLDER_EMAILS else s.owner.email)
        tz = self.text("Your time zone, like Europe/Oslo or Asia/Kolkata", s.owner.time_zone if s.owner.time_zone != "UTC" else "")
        try:
            ZoneInfo(tz or "UTC")
        except (ZoneInfoNotFoundError, ValueError):
            return Result("Your details", FAIL, f"{tz!r} is not a time zone", "Use a name from the tz database, like Europe/Oslo.")
        if "@" not in email:
            return Result("Your details", FAIL, f"{email!r} is not an email address", "Type your own email address.")
        set_value(self.config, "owner", "name", name)
        set_value(self.config, "owner", "display_names", [n.strip() for n in names.split(",") if n.strip()] or [name])
        set_value(self.config, "owner", "email", email)
        set_value(self.config, "owner", "time_zone", tz or "UTC")
        return self.check(checks.check_owner)

    def step_attendee(self) -> Result | None:
        s = self.settings()
        self.io.say("Attendee is the open-source program, running in Docker on this computer, that joins your meetings.\n"
                    "Start it with `saras attendee up`, open http://localhost:8000, create an account, then Settings > API Keys > Create.\n"
                    "Details: docs/attendee.md")
        if self.secret("ATTENDEE_API_KEY", "Attendee API key", s.attendee_api_key) is None and not s.attendee_api_key:
            return None
        return self.check(checks.check_attendee)

    def step_google(self) -> Result | None:
        s = self.settings()
        io = self.io
        io.say("Saras has its own Google account. People invite it to meetings, and it signs in to read that calendar.\n"
               "You need an OAuth client file: https://console.cloud.google.com > new project > enable Google Calendar API >\n"
               "Credentials > OAuth client ID > Desktop app > download JSON. Add Saras's account as a test user on the consent screen.\n"
               "Details: docs/accounts.md")
        current = s.google_client_file
        path = self.text("Path of the downloaded JSON file" + (" (Enter keeps the current one)" if current else " (Enter to skip for now)"))
        if path.lower() == "skip" or (not path and not current):
            return None
        if path:
            p = Path(path.strip('"\'')).expanduser()
            if not p.is_file():
                return Result("Saras's Google sign-in", FAIL, f"{p} is not a file", "Give the full path of the downloaded .json file.")
            set_env(self.env_file, "SARAS_GOOGLE_CLIENT_FILE", str(p.resolve()))
        s = self.settings()
        if not s.google_token_file.is_file() and io.confirm("Sign in as Saras's Google account now? A browser window opens"):
            try:
                self.hooks.calendar_connect(s)
            except Exception as e:  # CalendarError, ConfigError, timeouts: all just a failed step
                return Result("Saras's Google sign-in", FAIL, str(e), "Try again, signing in as Saras's own account (not yours).")
        first = self.check(checks.check_google)
        if first.status != OK:
            return first
        return self.check(checks.check_calendar)

    def step_gmail(self) -> Result | None:
        s = self.settings()
        self.io.say("Briefings are emailed from Saras's own Gmail account using an app password (not the normal password).\n"
                    "Sign in as Saras's account > https://myaccount.google.com/security > turn on 2-Step Verification >\n"
                    "https://myaccount.google.com/apppasswords > create one. Details: docs/accounts.md")
        addr = self.text("Saras's Gmail address" + ("" if s.gmail_address else " (Enter to skip for now)"), s.gmail_address)
        if not addr or addr.lower() == "skip":
            return None
        set_env(self.env_file, "GMAIL_ADDRESS", addr)
        if self.secret("GMAIL_APP_PASSWORD", "Gmail app password (16 characters)", s.gmail_app_password) is None and not s.gmail_app_password:
            return None
        return self.check(checks.check_gmail)

    def step_gemini(self) -> Result | None:
        s = self.settings()
        self.io.say("Gemini is the thinking part. Use the paid tier (turn on billing for the project) so your meetings are not used for training;\n"
                    "set a low budget alert, like $5. Get a key at https://aistudio.google.com/apikey. Details: docs/accounts.md")
        if self.secret("GEMINI_API_KEY", "Gemini API key", s.gemini_api_key) is None and not s.gemini_api_key:
            return None
        return self.check(checks.check_gemini)

    def step_modal(self) -> Result | None:
        s = self.settings()
        self.io.say("Speech (listening and your cloned voice) runs on a GPU in your own Modal account: https://modal.com.\n"
                    "Add a card for the $30 free monthly credit and SET A SPENDING LIMIT in Settings > Usage and billing.\n"
                    "Then run `modal token new` (or create a token in Settings > API tokens). Details: docs/accounts.md")
        a = self.secret("MODAL_TOKEN_ID", "Modal token id", s.modal_token_id)
        if a is None and not s.modal_token_id:
            return None
        if self.secret("MODAL_TOKEN_SECRET", "Modal token secret", s.modal_token_secret) is None and not s.modal_token_secret:
            return None
        if not s.speech_secret:
            set_env(self.env_file, "SARAS_SPEECH_SECRET", pysecrets.token_urlsafe(32))  # shared secret with your own Modal app
        return self.check(checks.check_modal)

    def step_github(self) -> Result | None:
        s = self.settings()
        self.io.say("Saras reads your recent GitHub work to prepare what you say. Create a fine-grained token at\n"
                    "https://github.com/settings/personal-access-tokens/new, only for the repos you choose, all READ-ONLY\n"
                    "(Contents, Pull requests, Issues, Metadata). Details: docs/accounts.md")
        if self.secret("SARAS_GITHUB_TOKEN", "GitHub token", s.github_token) is None and not s.github_token:
            return None
        current = ", ".join(s.github_repos)
        answer = self.text("Repos Saras may read, comma separated, like owner/name" + ("" if current else " (Enter to skip)"), current)
        try:
            repos = [normalise(r) for r in answer.split(",") if r.strip()]
        except ValueError as e:
            return Result("GitHub", FAIL, str(e), "Use owner/name, like acme/api.")
        if repos != list(s.github_repos):
            write_repos(self.config, repos)
        return self.check(checks.check_github)

    def step_voice(self) -> Result | None:
        s = self.settings()
        self.io.say("Saras speaks in your voice. Record 10 to 30 seconds of yourself talking normally, in a quiet room (WAV or MP3).\n"
                    "It is uploaded to a private volume in your own Modal account. You can also do this later on the Voice page.")
        already = voice_marker(s).is_file()
        path = self.text("Path of your recording" + (" (Enter keeps the uploaded one)" if already else " (Enter to skip for now)"))
        if path.lower() == "skip" or (not path and not already):
            return None
        if path:
            p = _typed_path(path)
            if p.is_dir():
                found = sorted(f.name for f in p.iterdir() if f.suffix.lower() in AUDIO_SUFFIXES)
                hint = ("Audio files there: " + ", ".join(found[:8])) if found else "No audio files (WAV, MP3, M4A, FLAC, OGG) there."
                return Result("Voice sample", FAIL, f"{p} is a folder, not a recording. {hint}",
                              f"Give the whole path of the file, e.g. {p / (found[0] if found else 'voice.m4a')}. Tip: drag the file into the Terminal window.")
            if not p.exists():
                return Result("Voice sample", FAIL, f"No file at {p}", "Check the name and folder. Tip: drag the file into the Terminal window to paste its exact path.")
            try:
                self.hooks.voice_upload(s, p)
            except Exception as e:
                return Result("Voice sample", FAIL, str(e), "Check the file (10 to 30 seconds, quiet) and that Modal is set up, then try again.")
        return self.check(checks.check_voice)

    def step_service(self) -> Result | None:
        if not self.io.confirm("Start Saras automatically when you log in (recommended: it must be running at meeting time)"):
            return None
        try:
            msg = self.hooks.service_install()
        except ConfigError as e:
            return Result("Start on login", FAIL, str(e), "Try `saras service install` again, or start `saras daemon` yourself.")
        return Result("Start on login", OK, msg)

    # ---- the loop --------------------------------------------------------------------
    def run_step(self, key: str) -> str:
        """Returns "done" or "skipped"."""
        step = next(s for s in STEPS if s.key == key)
        self.prepare_files()
        self.io.say(f"\n== {step.title} ==")
        while True:
            try:
                result = getattr(self, f"step_{key}")()
            except (ConfigError, ValueError) as e:
                result = Result(step.title, FAIL, str(e))
            if result is None:
                self.io.say("Skipped. Finish it later with: saras init --only " + key)
                return "skipped"
            mark = {OK: "ok", WARN: "ok, but", FAIL: "NOT WORKING"}[result.status]
            self.io.say(f"  [{mark}] {result.name}" + (f": {result.detail}" if result.detail else ""))
            if result.status != FAIL:
                if result.status == WARN and result.fix:
                    self.io.say(f"         {result.fix}")
                return "done"
            if result.fix:
                self.io.say(f"         fix: {result.fix}")
            if self.io.ask("Press Enter to try again, or type s to skip this step for now").lower().startswith("s"):
                self.io.say("Skipped; what you entered is saved. Finish it later with: saras init --only " + key)
                return "skipped"

    def run(self, only: str | None = None, redo: bool = False, list_only: bool = False) -> int:
        self.prepare_files()
        s = self.settings()
        progress = load_progress(s)
        if list_only:
            for st in STEPS:
                tag = "done" if st.key in progress["done"] else "skipped" if st.key in progress["skipped"] else "to do"
                self.io.say(f"{st.key:<9} {tag:<8} {st.title}")
            return 0
        if only and only not in KEYS:
            raise ValueError(f"No step called {only!r}. Steps: {', '.join(KEYS)}")
        todo = [only] if only else [k for k in KEYS if redo or k not in progress["done"]]
        if not todo:
            self.io.say("Every step is done. Run `saras doctor` to check that everything still works; `saras init --redo` asks again.")
            return 0
        if not only and progress["done"] and not redo:
            self.io.say("Welcome back: carrying on where you left off (steps already done are skipped; --redo asks them all again).")
        elif not only:
            self.io.say("Saras setup. Each step has a link and says why. Press Enter on a question to skip the step, and come back any time with `saras init`.")
        for key in todo:
            outcome = self.run_step(key)
            progress = load_progress(self.settings())
            for lst, other in (("done", "skipped"), ("skipped", "done")):
                if outcome == lst:
                    progress[lst] = sorted(set(progress[lst]) | {key})
                    progress[other] = [k for k in progress[other] if k != key]
            save_progress(self.settings(), progress)
        left = [k for k in KEYS if k not in load_progress(self.settings())["done"]]
        self.io.say("\nAll steps done. Run `saras doctor` for the full check." if not left else
                    f"\nStill to do: {', '.join(left)}. Run `saras init` to continue, then `saras doctor`.")
        return 0


def run_init(args, probes: Probes, config: Path, project: Path, io: IO | None = None, hooks: Hooks | None = None) -> int:
    from ..speech.voice import ModalVolumeStore, set_voice, voice_marker
    from .cli import service_manager

    hooks = hooks or Hooks()
    if hooks.voice_upload is None:
        hooks.voice_upload = lambda s, p: set_voice(p, ModalVolumeStore(s), voice_marker(s))
    if hooks.service_install is None:
        hooks.service_install = lambda: service_manager(args, probes).install()
    w = Wizard(io or IO(), probes, config, project, hooks)
    return w.run(only=args.only, redo=args.redo, list_only=args.list)
