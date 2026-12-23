"""A fake Google: the OAuth token endpoint and the Calendar events endpoints, over local HTTP."""

from __future__ import annotations

import aiohttp
from aiohttp import web

CLIENT_ID, CLIENT_SECRET = "client-id-123", "client-secret-xyz"
REFRESH, ACCESS, CODE = "refresh-token-SECRET", "access-token-SECRET", "auth-code-1"


class FakeGoogle:
    def __init__(self):
        self.events: list[dict] = []
        self.patches: list[tuple[str, dict]] = []
        self.token_forms: list[dict] = []
        self.list_queries: list[dict] = []
        self.fail_events = 0  # answer 500 this many times
        self.page_size = 0  # split lists in pages of this size when > 0
        self.runner: web.AppRunner | None = None
        self.url = ""

    async def start(self) -> None:
        app = web.Application()
        app.router.add_post("/token", self._token)
        app.router.add_get("/calendars/{cal}/events", self._list)
        app.router.add_patch("/calendars/{cal}/events/{eid}", self._patch)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{self.runner.addresses[0][1]}"

    async def stop(self) -> None:
        if self.runner:
            await self.runner.cleanup()

    def client_file(self, path):
        import json
        path.write_text(json.dumps({"installed": {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
                                                   "auth_uri": f"{self.url}/auth", "token_uri": f"{self.url}/token"}}), encoding="utf-8")
        return path

    async def _token(self, req: web.Request) -> web.Response:
        form = dict(await req.post())
        self.token_forms.append(form)
        if form.get("grant_type") == "authorization_code":
            if form.get("code") != CODE or not form.get("code_verifier"):
                return web.json_response({"error": "invalid_grant"}, status=400)
            return web.json_response({"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600})
        if form.get("refresh_token") != REFRESH:
            return web.json_response({"error": "invalid_grant"}, status=400)
        return web.json_response({"access_token": ACCESS, "expires_in": 3600})

    def _authed(self, req) -> bool:
        return req.headers.get("Authorization") == f"Bearer {ACCESS}"

    async def _list(self, req: web.Request) -> web.Response:
        if not self._authed(req):
            return web.json_response({}, status=401)
        if self.fail_events:
            self.fail_events -= 1
            return web.json_response({}, status=500)
        self.list_queries.append(dict(req.query))
        items = self.events
        if self.page_size:
            start = int(req.query.get("pageToken") or 0)
            chunk = items[start:start + self.page_size]
            nxt = start + self.page_size
            return web.json_response({"items": chunk, **({"nextPageToken": str(nxt)} if nxt < len(items) else {})})
        return web.json_response({"items": items})

    async def _patch(self, req: web.Request) -> web.Response:
        if not self._authed(req):
            return web.json_response({}, status=401)
        body = await req.json()
        self.patches.append((req.match_info["eid"], body))
        for e in self.events:
            if e["id"] == req.match_info["eid"]:
                e.update(body)
        return web.json_response({})


def event(eid="e1", title="Standup", start="2026-12-23T10:00:00+01:00", end="2026-12-23T10:30:00+01:00",
          meet="https://meet.google.com/abc-defg-hij", response="needsAction", **extra) -> dict:
    e = {"id": eid, "summary": title, "status": "confirmed", "start": {"dateTime": start}, "end": {"dateTime": end},
         "organizer": {"email": "boss@example.com"},
         "attendees": [{"email": "boss@example.com", "responseStatus": "accepted"},
                       {"email": "saras@example.com", "self": True, "responseStatus": response}]}
    if meet:
        e["hangoutLink"] = meet
    e.update(extra)
    return e
