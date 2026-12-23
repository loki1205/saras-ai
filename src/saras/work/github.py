"""Read-only GitHub reader. It only ever issues GET requests, and only for the repos on the list."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import aiohttp


API = "https://api.github.com"
CACHE_SECONDS = 600
MAX_PAGES = 5
PER_PAGE = 50
MAX_PR_DETAIL = 30  # PRs whose reviews and comments are looked at, newest first


class GitHubError(Exception):
    pass


class RateLimited(GitHubError):
    pass


@dataclass(frozen=True)
class Item:
    """One thing that happened. kind: commit | pr_opened | pr_merged | pr_reviewed | pr_open | issue_opened |
    issue_closed | issue_assigned | review_comment"""

    kind: str
    repo: str
    title: str
    when: str  # ISO 8601, UTC
    state: str = ""  # open | closed | merged
    number: int = 0  # kept for matching only; never spoken
    detail: str = ""

    @property
    def at(self) -> datetime:
        return parse_time(self.when)


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


# fetch(path, params) -> (json body, response headers). A fake can replace it in tests.
Fetch = Callable[[str, dict], Awaitable[tuple[object, dict]]]


class HttpFetch:
    """GET requests with the token. Nothing else is implemented, so Saras cannot change anything on GitHub."""

    def __init__(self, token: str, session: aiohttp.ClientSession | None = None):
        self._token, self._session = token, session

    async def __call__(self, path: str, params: dict) -> tuple[object, dict]:
        if self._session is None:
            self._session = aiohttp.ClientSession()
        url = path if path.startswith("http") else API + path
        try:
            async with self._session.get(
                url, params=params or None, timeout=aiohttp.ClientTimeout(total=20),
                headers={"Authorization": f"Bearer {self._token}", "Accept": "application/vnd.github+json",
                         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "saras"},
            ) as r:
                headers = {k.lower(): v for k, v in r.headers.items()}
                body = await r.json(content_type=None)
                if r.status in (403, 429) and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers):
                    raise RateLimited(f"GitHub rate limit reached; resets at {headers.get('x-ratelimit-reset', 'an unknown time')}.")
                if r.status == 401:
                    raise GitHubError("GitHub rejected the token (401). Check SARAS_GITHUB_TOKEN.")
                if r.status >= 400:
                    msg = body.get("message", "") if isinstance(body, dict) else ""
                    raise GitHubError(f"GitHub returned {r.status} for {path.split('?')[0]}: {msg[:150]}")
                return body, headers
        except (aiohttp.ClientError, TimeoutError) as e:
            raise GitHubError(f"GitHub request failed: {type(e).__name__}") from e

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


def _next_link(headers: dict) -> str | None:
    m = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("link", ""))
    return m.group(1) if m else None


class GitHubReader:
    def __init__(self, fetch: Fetch, repos: list[str] | tuple[str, ...], user: str = "",
                 cache_path: Path | None = None, clock: Callable[[], float] = time.time):
        self.fetch, self.repos, self.user = fetch, list(repos), user
        self.cache_path, self.clock = cache_path, clock

    # ---- paging -------------------------------------------------------------------

    async def _pages(self, path: str, params: dict) -> list[dict]:
        out: list = []
        target: str | None = path
        p = dict(params, per_page=PER_PAGE)
        for _ in range(MAX_PAGES):
            body, headers = await self.fetch(target, p)
            if not isinstance(body, list):
                raise GitHubError("GitHub returned an unexpected answer")
            out += body
            target = _next_link(headers)
            if not target:
                break
            p = {}  # the next link carries its own query
        return out

    async def _login(self) -> str:
        if not self.user:
            body, _ = await self.fetch("/user", {})
            self.user = str(body.get("login", "")) if isinstance(body, dict) else ""
            if not self.user:
                raise GitHubError("Could not find the GitHub user for this token; set [github] user in saras.toml.")
        return self.user

    # ---- cache --------------------------------------------------------------------

    def _key(self, since: datetime) -> str:
        return json.dumps([sorted(r.lower() for r in self.repos), since.astimezone(UTC).strftime("%Y-%m-%dT%H")])

    def _cache_get(self, key: str) -> list[Item] | None:
        if not self.cache_path or not self.cache_path.is_file():
            return None
        try:
            c = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if c["key"] == key and self.clock() - c["saved"] < CACHE_SECONDS:
                return [Item(**i) for i in c["items"]]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def _cache_put(self, key: str, items: list[Item]) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps({"key": key, "saved": self.clock(), "items": [asdict(i) for i in items]}), encoding="utf-8")
        except OSError:
            pass

    # ---- reading ------------------------------------------------------------------

    async def activity(self, since: datetime) -> list[Item]:
        """Everything the user did on the listed repos since `since`, plus what is still open for them."""
        if not self.repos:
            return []
        key = self._key(since)
        if (hit := self._cache_get(key)) is not None:
            return hit
        me = await self._login()
        results = await asyncio.gather(*(self._repo(r, me, since) for r in self.repos))
        items = sorted((i for part in results for i in part), key=lambda i: i.when, reverse=True)
        self._cache_put(key, items)
        return items

    async def _repo(self, repo: str, me: str, since: datetime) -> list[Item]:
        iso = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        items: list[Item] = []
        for c in await self._pages(f"/repos/{repo}/commits", {"author": me, "since": iso}):
            commit = c.get("commit") or {}
            when = ((commit.get("author") or {}).get("date")) or ""
            if when:
                items.append(Item("commit", repo, (commit.get("message") or "").splitlines()[0][:120], when))
        prs = await self._pages(f"/repos/{repo}/pulls", {"state": "all", "sort": "updated", "direction": "desc"})
        recent = [p for p in prs if parse_time(p["updated_at"]) >= since or p.get("state") == "open"]
        for p in recent[:MAX_PR_DETAIL]:
            items += await self._pull(repo, me, p, since)
        # PRs are shown through the pulls endpoint above; the issues endpoint also lists them, so skip those.
        for i in await self._pages(f"/repos/{repo}/issues", {"state": "all", "since": iso, "sort": "updated", "direction": "desc"}):
            if "pull_request" in i:
                continue
            items += [x for x in self._issue(repo, me, i, since) if x.kind != "issue_assigned"]
        # Open issues assigned to the user are still current work however long ago they were touched.
        for i in await self._pages(f"/repos/{repo}/issues", {"state": "open", "assignee": me}):
            if "pull_request" not in i:
                items += [x for x in self._issue(repo, me, i, since) if x.kind == "issue_assigned"]
        return items

    async def _pull(self, repo: str, me: str, p: dict, since: datetime) -> list[Item]:
        n, title = p["number"], (p.get("title") or "")[:120]
        mine = ((p.get("user") or {}).get("login") or "").lower() == me.lower()
        merged = bool(p.get("merged_at"))
        state = "merged" if merged else p.get("state", "")
        out: list[Item] = []
        if mine and parse_time(p["created_at"]) >= since:
            out.append(Item("pr_opened", repo, title, p["created_at"], state, n))
        if merged and ((p.get("merged_by") or {}).get("login") or "").lower() == me.lower() and parse_time(p["merged_at"]) >= since:
            out.append(Item("pr_merged", repo, title, p["merged_at"], "merged", n))
        elif mine and merged and parse_time(p["merged_at"]) >= since:
            out.append(Item("pr_merged", repo, title, p["merged_at"], "merged", n))
        if mine and p.get("state") == "open":
            out.append(Item("pr_open", repo, title, p["updated_at"], "open", n, "draft" if p.get("draft") else ""))
        if not mine and parse_time(p["updated_at"]) >= since:
            for r in await self._pages(f"/repos/{repo}/pulls/{n}/reviews", {}):
                if ((r.get("user") or {}).get("login") or "").lower() == me.lower() and r.get("submitted_at") \
                        and parse_time(r["submitted_at"]) >= since:
                    out.append(Item("pr_reviewed", repo, title, r["submitted_at"], state, n, (r.get("state") or "").lower()))
                    break
        if mine and parse_time(p["updated_at"]) >= since:
            for c in await self._pages(f"/repos/{repo}/pulls/{n}/comments", {}):
                who = ((c.get("user") or {}).get("login") or "")
                if who.lower() != me.lower() and parse_time(c["created_at"]) >= since:
                    out.append(Item("review_comment", repo, title, c["created_at"], state, n, (c.get("body") or "")[:160]))
        return out

    @staticmethod
    def _issue(repo: str, me: str, i: dict, since: datetime) -> list[Item]:
        n, title = i["number"], (i.get("title") or "")[:120]
        login = lambda k: ((i.get(k) or {}).get("login") or "").lower()  # noqa: E731
        m = me.lower()
        out: list[Item] = []
        assigned = m in {((a or {}).get("login") or "").lower() for a in (i.get("assignees") or [])}
        if login("user") == m and parse_time(i["created_at"]) >= since:
            out.append(Item("issue_opened", repo, title, i["created_at"], i.get("state", ""), n))
        if i.get("closed_at") and login("closed_by") == m and parse_time(i["closed_at"]) >= since:
            out.append(Item("issue_closed", repo, title, i["closed_at"], "closed", n))
        if assigned and i.get("state") == "open":
            out.append(Item("issue_assigned", repo, title, i["updated_at"], "open", n))
        return out


def new_reader_sync(settings, fetch: Fetch | None = None) -> GitHubReader:
    return GitHubReader(fetch or HttpFetch(settings.require_github_token()), settings.github_repos, settings.github_user,
                        settings.state_dir / "github-cache.json")


