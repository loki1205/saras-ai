"""Saras's own Google Calendar: read the events it is invited to, find Meet links, accept invites.

Access is Google Calendar API v3 on Saras's account through OAuth (desktop flow, run once with
`saras calendar connect`). Only the refresh token is kept, in a private file in the state directory.
Tokens are never logged and never appear in error messages.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets as pysecrets
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

from ..logs import log
from ..settings import ConfigError, Settings

SCOPE = "https://www.googleapis.com/auth/calendar.events"
API_BASE = "https://www.googleapis.com/calendar/v3"

MEET_RE = re.compile(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}\b", re.I)
OTHER_RE = re.compile(r"https://[\w.-]*?(zoom\.us|zoom\.com|zoomgov\.com|teams\.microsoft\.com|teams\.live\.com)/[^\s\"<>]+", re.I)


class CalendarError(RuntimeError):
    pass


@dataclass
class CalEvent:
    id: str
    title: str
    start: float  # epoch seconds
    end: float
    url: str = ""  # the Google Meet link, when there is one
    other: str = ""  # "Zoom" or "Teams" when the link is one of those
    cancelled: bool = False
    response: str = ""  # Saras's answer: accepted | tentative | declined | needsAction | "" (no say, e.g. its own event)
    attendees: list[dict] = field(default_factory=list)


class CalendarApi(Protocol):
    async def list_events(self, time_min: float, time_max: float) -> list[dict]: ...
    async def accept(self, event: CalEvent) -> None: ...
    async def close(self) -> None: ...


def find_links(raw: dict) -> tuple[str, str]:
    """(meet url, other platform) from the event's conference data, hangout link, location and description."""
    texts = [raw.get("hangoutLink") or ""]
    for ep in (raw.get("conferenceData") or {}).get("entryPoints") or []:
        texts.append(ep.get("uri") or "")
    texts += [raw.get("location") or "", raw.get("description") or ""]
    for t in texts:
        if m := MEET_RE.search(t):
            return m.group(0).lower(), ""
    for t in texts:
        if m := OTHER_RE.search(t):
            return "", "Teams" if "teams" in m.group(1).lower() else "Zoom"
    return "", ""


def _when(d: dict) -> float | None:
    if "dateTime" not in d:  # all-day events have no time of day
        return None
    dt = datetime.fromisoformat(d["dateTime"].replace("Z", "+00:00"))
    if dt.tzinfo is None:  # the API always sends an offset, but be safe
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def parse_event(raw: dict) -> CalEvent | None:
    """A CalEvent, or None for events that cannot be meetings (all-day, no id)."""
    if not raw.get("id"):
        return None
    cancelled = raw.get("status") == "cancelled"
    start, end = _when(raw.get("start") or {}), _when(raw.get("end") or {})
    if (start is None or end is None) and not cancelled:
        return None
    url, other = find_links(raw)
    response = ""
    for a in raw.get("attendees") or []:
        if a.get("self"):
            response = a.get("responseStatus", "")
    if not response and (raw.get("organizer") or {}).get("self"):
        response = "accepted"
    return CalEvent(raw["id"], raw.get("summary") or "(no title)", start or 0.0, end or 0.0, url, other, cancelled, response,
                    list(raw.get("attendees") or []))


# ---- OAuth ------------------------------------------------------------------------


def _client(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ConfigError(f"Could not read the Google OAuth client file {path}: {type(e).__name__}") from None
    c = data.get("installed") or data.get("web")
    if not c or not c.get("client_id"):
        raise ConfigError(f"{path} is not a Google OAuth client file (download the 'Desktop app' client as JSON; see OWNER-SETUP.md, C7).")
    return c


def _save_token(path: Path, refresh_token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"refresh_token": refresh_token}, f)
    os.chmod(path, 0o600)


def _load_token(path: Path) -> str:
    try:
        return json.loads(path.read_text(encoding="utf-8"))["refresh_token"]
    except (OSError, KeyError, json.JSONDecodeError):
        raise ConfigError("Saras is not connected to Google Calendar yet. Run: saras calendar connect") from None


async def _token_request(http: aiohttp.ClientSession, url: str, form: dict) -> dict:
    """POST to Google's token endpoint. Errors say what Google said, never what was sent."""
    try:
        async with http.post(url, data=form) as r:
            body = await r.json(content_type=None)
            if r.status != 200:
                raise CalendarError(f"Google refused the sign-in ({r.status}: {body.get('error', 'error')}).")
            return body
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        raise CalendarError(f"Could not reach Google to sign in ({type(e).__name__}).") from None


async def connect(settings: Settings, open_browser: Callable[[str], object] = webbrowser.open, say: Callable[[str], None] = print,
                  timeout: float = 300) -> None:
    """The one-time desktop OAuth flow: sign in as Saras's account in a browser; keep the refresh token."""
    c = _client(settings.require_google_client())
    verifier = pysecrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = pysecrets.token_urlsafe(16)
    got: asyncio.Future = asyncio.get_running_loop().create_future()

    async def handler(req: web.Request) -> web.Response:
        q = req.query
        if q.get("state") != state:
            return web.Response(status=400, text="Unexpected request.")
        if not got.done():
            got.set_result(q.get("code") or ("error:" + q.get("error", "no code")))
        return web.Response(text="Saras is connected to Google Calendar. You can close this tab.")

    app = web.Application()
    app.router.add_get("/", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    redirect = f"http://127.0.0.1:{port}"
    url = c.get("auth_uri", "https://accounts.google.com/o/oauth2/v2/auth") + "?" + urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256"})
    try:
        say("Sign in as Saras's own Google account in the browser. If it does not open, open this address:\n" + url)
        open_browser(url)
        code = await asyncio.wait_for(got, timeout)
        if code.startswith("error:"):
            raise CalendarError(f"Google sign-in was not completed ({code[6:]}).")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
            tok = await _token_request(http, c.get("token_uri", "https://oauth2.googleapis.com/token"), {
                "code": code, "client_id": c["client_id"], "client_secret": c.get("client_secret", ""), "redirect_uri": redirect,
                "grant_type": "authorization_code", "code_verifier": verifier})
        if not tok.get("refresh_token"):
            raise CalendarError("Google did not return a refresh token. Remove Saras from myaccount.google.com/permissions and try again.")
        _save_token(settings.google_token_file, tok["refresh_token"])
    except TimeoutError:
        raise CalendarError("Timed out waiting for the Google sign-in.") from None
    finally:
        await runner.cleanup()
    log.info("Google Calendar connected")


# ---- the API ----------------------------------------------------------------------


def _rfc3339(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GoogleCalendar:
    def __init__(self, settings: Settings, base_url: str = API_BASE, http: aiohttp.ClientSession | None = None):
        self.settings, self.base = settings, base_url.rstrip("/")
        self._http = http
        self._access = ""
        self._expires = 0.0

    def _session(self) -> aiohttp.ClientSession:
        if self._http is None:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        return self._http

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()
            self._http = None

    async def _token(self) -> str:
        if self._access and time.time() < self._expires - 60:
            return self._access
        c = _client(self.settings.require_google_client())
        tok = await _token_request(self._session(), c.get("token_uri", "https://oauth2.googleapis.com/token"), {
            "client_id": c["client_id"], "client_secret": c.get("client_secret", ""),
            "refresh_token": _load_token(self.settings.google_token_file), "grant_type": "refresh_token"})
        self._access = tok["access_token"]
        self._expires = time.time() + float(tok.get("expires_in", 3600))
        return self._access

    async def _call(self, method: str, path: str, **kw) -> dict:
        headers = {"Authorization": f"Bearer {await self._token()}"}
        try:
            async with self._session().request(method, f"{self.base}{path}", headers=headers, **kw) as r:
                if r.status >= 400:
                    raise CalendarError(f"Google Calendar answered {r.status} for {method} {path.split('?')[0].rsplit('/', 1)[0]}.")
                return await r.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as e:
            raise CalendarError(f"Could not reach Google Calendar ({type(e).__name__}).") from None

    async def list_events(self, time_min: float, time_max: float) -> list[dict]:
        cal = self.settings.calendar_id.replace("/", "%2F")
        events: list[dict] = []
        page = ""
        while True:
            q = {"singleEvents": "true", "showDeleted": "true", "orderBy": "startTime", "timeMin": _rfc3339(time_min),
                 "timeMax": _rfc3339(time_max), "maxResults": "250"}
            if page:
                q["pageToken"] = page
            data = await self._call("GET", f"/calendars/{cal}/events?{urlencode(q)}")
            events += data.get("items", [])
            page = data.get("nextPageToken", "")
            if not page:
                return events

    async def accept(self, event: CalEvent) -> None:
        """Answer yes to the invite, so the organiser sees Saras is coming."""
        cal = self.settings.calendar_id.replace("/", "%2F")
        attendees = [{**a, "responseStatus": "accepted"} if a.get("self") else a for a in event.attendees]
        await self._call("PATCH", f"/calendars/{cal}/events/{event.id}?sendUpdates=all", json={"attendees": attendees})
