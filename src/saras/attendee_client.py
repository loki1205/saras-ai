"""Thin async client for Attendee's REST API. The API key is never logged."""

from __future__ import annotations

import aiohttp

from .logs import redact


class AttendeeError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class AttendeeClient:
    def __init__(self, base_url: str, api_key: str, session: aiohttp.ClientSession | None = None):
        self.base_url = base_url.rstrip("/")
        self._key = api_key
        self._session = session
        self._own_session = session is None

    async def __aenter__(self) -> AttendeeClient:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def close(self) -> None:
        if self._session is not None and self._own_session:
            await self._session.close()
        self._session = None

    async def _request(self, method: str, path: str, json: dict | None = None):
        url = path if path.startswith("http") else f"{self.base_url}/api/v1{path}"
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        headers = {"Authorization": f"Token {self._key}", "Content-Type": "application/json"}
        try:
            async with self._session.request(
                method, url, json=json, headers=headers
            ) as resp:
                body = await resp.text()
                if resp.status >= 400:
                    raise AttendeeError(
                        redact(f"Attendee {method} {path} failed: {resp.status} {body[:300]}", [self._key]),
                        resp.status,
                    )
                return await resp.json() if body else {}
        except aiohttp.ClientError as e:
            raise AttendeeError(redact(f"Cannot reach Attendee at {self.base_url}: {e}", [self._key])) from e

    async def create_bot(self, payload: dict) -> dict:
        return await self._request("POST", "/bots", payload)

    async def get_bot(self, bot_id: str) -> dict:
        return await self._request("GET", f"/bots/{bot_id}")

    async def leave(self, bot_id: str) -> dict:
        return await self._request("POST", f"/bots/{bot_id}/leave", {})

    async def send_chat_message(self, bot_id: str, message: str) -> dict:
        return await self._request("POST", f"/bots/{bot_id}/send_chat_message", {"message": message})

    async def transcript(self, bot_id: str) -> list[dict]:
        return await self._request("GET", f"/bots/{bot_id}/transcript")

    async def chat_messages(self, bot_id: str) -> list[dict]:
        """Chat messages seen in the meeting (cursor-paginated like participant events)."""
        out: list[dict] = []
        res = await self._request("GET", f"/bots/{bot_id}/chat_messages")
        for _ in range(50):
            if not isinstance(res, dict):
                return out + list(res)
            out += res.get("results", [])
            if not res.get("next"):
                break
            res = await self._request("GET", res["next"])
        return out

    async def participant_events(self, bot_id: str) -> list[dict]:
        """All participant events (the API is cursor-paginated: follow `next`)."""
        out: list[dict] = []
        res = await self._request("GET", f"/bots/{bot_id}/participant_events")
        for _ in range(50):
            if not isinstance(res, dict):
                return out + list(res)
            out += res.get("results", [])
            if not res.get("next"):
                break
            res = await self._request("GET", res["next"])
        return out
