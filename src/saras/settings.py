"""One settings module: secrets from .env / environment, owner and options from saras.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Owner:
    """The person Saras stands in for. Nothing about any one person is hard-coded."""

    name: str
    email: str = ""
    time_zone: str = "UTC"
    display_names: tuple[str, ...] = ()

    @property
    def bot_display_name(self) -> str:
        return f"Saras ({self.name}'s AI assistant)"

    @property
    def announcement(self) -> str:
        return (
            f"Hi, I'm Saras, {self.name}'s AI assistant. I'm taking notes for them "
            "and may answer questions about their work."
        )


@dataclass(frozen=True)
class Settings:
    owner: Owner
    attendee_api_key: str = field(default="", repr=False)
    attendee_base_url: str = "http://localhost:8000"
    # speech (Story 2)
    speech_secret: str = field(default="", repr=False)  # shared secret for the Modal websocket
    modal_token_id: str = field(default="", repr=False)
    modal_token_secret: str = field(default="", repr=False)
    modal_url: str = ""  # websocket URL of the deployed saras-speech app (saved by `saras warm`)
    gpu: str = "T4"
    gpu_hourly_usd: float = 0.59  # Modal T4 list price, used for the spend estimate only
    monthly_limit_usd: float = 25.0
    gpu_idle_seconds: int = 300
    voice_volume: str = "saras-voice"
    languages: tuple[str, ...] = ()  # e.g. ("en", "hi"): stops Whisper guessing other languages for accented English
    whisper_beam: int = 1  # 5: more accurate (accents, names), roughly 0.2-0.5 s slower per line
    whisper_model: str = "large-v3-turbo"  # "large-v3": more accurate with accents, a little slower
    # brain (Story 3)
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-2.5-flash"
    gemini_fallback_model: str = "gemini-flash-lite-latest"  # used at once when the main model is busy (503/429)
    meeting_cost_cap_usd: float = 0.50  # past this, Saras only defers
    max_chime_ins: int = 3
    quick_answers: bool = True  # standup questions answered at once from the update, voiced ahead of time
    quick_acknowledge: bool = True  # a short "Let me check." while the full answer is worked out
    gemini_input_usd_per_mtok: float = 0.30  # used only for the cost estimate
    gemini_output_usd_per_mtok: float = 2.50
    # work context (Story 4)
    github_token: str = field(default="", repr=False)  # fine-grained, read-only
    github_repos: tuple[str, ...] = ()  # the only repos Saras ever reads
    github_user: str = ""  # login; found from the token when empty
    working_days: tuple[int, ...] = (0, 1, 2, 3, 4)  # Monday=0
    context_days: int = 14
    max_context_tokens: int = 4000
    update_path: Path = Path("update.md")
    # email briefing (Story 5)
    gmail_address: str = ""  # Saras's own Gmail account: briefings are sent from it
    gmail_app_password: str = field(default="", repr=False)
    briefing_to: str = ""  # where briefings go; the owner's email when empty
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465  # 465 = TLS from the start, 587 = STARTTLS, anything else = plain (tests only)
    briefing_retry_minutes: float = 30
    briefing_keep_days: int = 30
    keep_meetings: bool = False  # keep the transcript, audio and record after the briefing is sent
    eval_capture: bool = False  # Story 8: allow `saras eval capture` to turn a kept meeting into an eval scenario
    # calendar and auto-join (Story 6)
    google_client_file: str = ""  # OAuth client file (desktop app) for Saras's Google Calendar
    calendar_id: str = "primary"  # Saras's own calendar
    calendar_poll_minutes: float = 5
    prepare_lead_minutes: float = 60  # prepare the update this long before the start
    warm_lead_minutes: float = 3  # start the speech GPU this long before the start
    late_start_minutes: float = 10  # join at once if a marked meeting is under way and younger than this
    calendar_horizon_hours: float = 48  # how far ahead the calendar is read
    ui_port: int = 8787  # the local page (Story 7); it only ever listens on 127.0.0.1
    realtime_host: str = "auto"  # "auto": this computer only (see local/net.py); never 0.0.0.0 unless you set it
    realtime_port: int = 8765
    realtime_public_url: str = "ws://host.docker.internal:8765"
    caption_language: str = "en-US"
    max_meeting_minutes: float = 90
    alone_grace_seconds: float = 20
    join_timeout_seconds: float = 600
    poll_interval_seconds: float = 1.0
    state_dir: Path = field(default_factory=lambda: Path.home() / ".saras")
    recordings_dir: Path = Path("recordings")

    @property
    def secrets(self) -> list[str]:
        return [s for s in (self.attendee_api_key, self.speech_secret, self.modal_token_id, self.modal_token_secret, self.gemini_api_key, self.github_token, self.gmail_app_password) if s]

    def require_gemini_key(self) -> str:
        if not self.gemini_api_key:
            raise ConfigError("GEMINI_API_KEY is not set. Put it in .env (see OWNER-SETUP.md, section C4).")
        return self.gemini_api_key

    def require_github_token(self) -> str:
        if not self.github_token:
            raise ConfigError("SARAS_GITHUB_TOKEN is not set. Put it in .env (see OWNER-SETUP.md, section C5).")
        return self.github_token

    @property
    def briefing_recipient(self) -> str:
        return self.briefing_to or self.owner.email

    def require_mail(self) -> None:
        missing = [n for n, v in (("GMAIL_ADDRESS", self.gmail_address), ("GMAIL_APP_PASSWORD", self.gmail_app_password)) if not v]
        if missing:
            raise ConfigError(f"{' and '.join(missing)} not set. Put them in .env (see OWNER-SETUP.md, section C6).")
        if not self.briefing_recipient:
            raise ConfigError("No address to send briefings to: set BRIEFING_TO in .env or owner.email in saras.toml.")

    @property
    def meetings_dir(self) -> Path:
        return self.state_dir / "meetings"

    @property
    def briefings_dir(self) -> Path:
        return self.state_dir / "briefings"

    @property
    def jobs_db(self) -> Path:
        return self.state_dir / "schedule.db"

    @property
    def google_token_file(self) -> Path:
        return self.state_dir / "google-calendar-token.json"

    def require_google_client(self) -> Path:
        if not self.google_client_file:
            raise ConfigError("SARAS_GOOGLE_CLIENT_FILE is not set. Put the path of your Google OAuth client file in .env (see OWNER-SETUP.md, section C7).")
        path = Path(self.google_client_file).expanduser()
        if not path.is_file():
            raise ConfigError(f"SARAS_GOOGLE_CLIENT_FILE points at {path}, which is not a file (see OWNER-SETUP.md, section C7).")
        return path

    @property
    def notes_db(self) -> Path:
        return self.state_dir / "notes.db"

    def require_api_key(self) -> str:
        if not self.attendee_api_key:
            raise ConfigError("ATTENDEE_API_KEY is not set. Put it in .env (see docs/attendee.md).")
        return self.attendee_api_key


DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_working_days(values) -> tuple[int, ...]:
    days = []
    for v in values:
        key = str(v).strip().lower()[:3]
        if key not in DAY_NAMES:
            raise ConfigError(f"[work] working_days: {v!r} is not a day (use mon, tue, ...).")
        days.append(DAY_NAMES.index(key))
    if not days:
        raise ConfigError("[work] working_days must not be empty.")
    return tuple(sorted(set(days)))


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    return values


def load_settings(
    config_path: Path | str | None = None,
    env: dict[str, str] | None = None,
    env_file: Path | str = ".env",
) -> Settings:
    """Read saras.toml (or $SARAS_CONFIG) and .env. Real environment variables win over .env."""
    merged = parse_env_file(Path(env_file))
    # Values copied around (a Windows .env, a GitHub secret) can carry quotes, a trailing \r or spaces.
    merged.update({k: v.strip().strip("'\"").strip() for k, v in (os.environ if env is None else env).items()})

    path = Path(config_path or merged.get("SARAS_CONFIG") or "saras.toml")
    if not path.is_file():
        raise ConfigError(
            f"No config file at {path}. Copy saras.example.toml to saras.toml and fill in the owner."
        )
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from e

    o = data.get("owner") or {}
    if not o.get("name"):
        raise ConfigError(f"{path}: [owner] name is required.")
    owner = Owner(
        name=o["name"],
        email=o.get("email", ""),
        time_zone=o.get("time_zone", "UTC"),
        display_names=tuple(o.get("display_names") or (o["name"],)),
    )
    m, a, r = data.get("meetings", {}), data.get("attendee", {}), data.get("realtime", {})
    kwargs: dict = {}
    if "max_minutes" in m:
        kwargs["max_meeting_minutes"] = float(m["max_minutes"])
    if "caption_language" in m:
        kwargs["caption_language"] = m["caption_language"]
    if "alone_grace_seconds" in m:
        kwargs["alone_grace_seconds"] = float(m["alone_grace_seconds"])
    if "base_url" in a:
        kwargs["attendee_base_url"] = a["base_url"].rstrip("/")
    if "port" in r:
        kwargs["realtime_port"] = int(r["port"])
        kwargs["realtime_public_url"] = f"ws://host.docker.internal:{int(r['port'])}"
    if "host" in r:
        kwargs["realtime_host"] = str(r["host"])
    if "public_url" in r:
        kwargs["realtime_public_url"] = r["public_url"].rstrip("/")
    sp = data.get("speech", {})
    for key, attr, cast in [("gpu", "gpu", str), ("gpu_hourly_usd", "gpu_hourly_usd", float),
                            ("monthly_limit_usd", "monthly_limit_usd", float),
                            ("idle_seconds", "gpu_idle_seconds", int), ("modal_url", "modal_url", str),
                            ("voice_volume", "voice_volume", str), ("whisper_model", "whisper_model", str), ("whisper_beam", "whisper_beam", int)]:
        if key in sp:
            kwargs[attr] = cast(sp[key])
    if "languages" in sp:
        langs = sp["languages"]
        kwargs["languages"] = tuple(str(x).strip().lower() for x in ([langs] if isinstance(langs, str) else langs) if str(x).strip())
    br = data.get("brain", {})
    for key, attr, cast in [("model", "gemini_model", str), ("fallback_model", "gemini_fallback_model", str), ("cost_cap_usd", "meeting_cost_cap_usd", float),
                            ("max_chime_ins", "max_chime_ins", int),
                            ("quick_answers", "quick_answers", bool), ("quick_acknowledge", "quick_acknowledge", bool),
                            ("input_usd_per_mtok", "gemini_input_usd_per_mtok", float),
                            ("output_usd_per_mtok", "gemini_output_usd_per_mtok", float)]:
        if key in br:
            kwargs[attr] = cast(br[key])
    gh, wk = data.get("github", {}), data.get("work", {})
    if "repos" in gh:
        kwargs["github_repos"] = tuple(str(x) for x in gh["repos"])
    if "user" in gh:
        kwargs["github_user"] = str(gh["user"])
    if "working_days" in wk:
        kwargs["working_days"] = parse_working_days(wk["working_days"])
    if "context_days" in wk:
        kwargs["context_days"] = int(wk["context_days"])
    if "update_path" in wk:
        kwargs["update_path"] = Path(wk["update_path"])
    bf = data.get("briefing", {})
    for key, attr, cast in [("smtp_host", "smtp_host", str), ("smtp_port", "smtp_port", int),
                            ("retry_minutes", "briefing_retry_minutes", float), ("keep_days", "briefing_keep_days", int)]:
        if key in bf:
            kwargs[attr] = cast(bf[key])
    cal = data.get("calendar", {})
    for key, attr, cast in [("calendar_id", "calendar_id", str), ("poll_minutes", "calendar_poll_minutes", float),
                            ("prepare_lead_minutes", "prepare_lead_minutes", float), ("warm_lead_minutes", "warm_lead_minutes", float),
                            ("late_start_minutes", "late_start_minutes", float), ("horizon_hours", "calendar_horizon_hours", float)]:
        if key in cal:
            kwargs[attr] = cast(cal[key])
    ui = data.get("ui", {})
    if "port" in ui:
        kwargs["ui_port"] = int(ui["port"])
    if "keep_meetings" in data:
        kwargs["keep_meetings"] = bool(data["keep_meetings"])
    if "eval_capture" in data:
        kwargs["eval_capture"] = bool(data["eval_capture"])
    if merged.get("SARAS_STATE_DIR"):
        kwargs["state_dir"] = Path(merged["SARAS_STATE_DIR"])
    return Settings(
        owner=owner,
        attendee_api_key=merged.get("ATTENDEE_API_KEY", ""),
        speech_secret=merged.get("SARAS_SPEECH_SECRET", ""),
        modal_token_id=merged.get("MODAL_TOKEN_ID", ""),
        modal_token_secret=merged.get("MODAL_TOKEN_SECRET", ""),
        gemini_api_key=merged.get("GEMINI_API_KEY", ""),
        github_token=merged.get("SARAS_GITHUB_TOKEN", ""),
        gmail_address=merged.get("GMAIL_ADDRESS", ""),
        gmail_app_password=merged.get("GMAIL_APP_PASSWORD", ""),
        briefing_to=merged.get("BRIEFING_TO", ""),
        google_client_file=merged.get("SARAS_GOOGLE_CLIENT_FILE", ""),
        **kwargs,
    )
