"""A fake GitHub: canned responses in the shape of the real REST API. Nothing touches the network."""

import re
from urllib.parse import parse_qsl, urlparse

ME = "ada-e"
LISTED = "acme/api"
OTHER_LISTED = "acme/web"
SECRET = "ada-e/personal-secret"  # never on the list: must never be asked for or mentioned


def user(login):
    return {"login": login}


def commit(msg, when):
    return {"sha": "x", "commit": {"message": msg + "\n\nbody", "author": {"date": when}}}


def pr(n, title, author, created, updated, state="open", merged_at=None, merged_by=None, draft=False):
    return {"number": n, "title": title, "user": user(author), "created_at": created, "updated_at": updated,
            "state": state, "merged_at": merged_at, "merged_by": user(merged_by) if merged_by else None, "draft": draft}


def issue(n, title, author, created, updated, state="open", assignees=(), closed_at=None, closed_by=None, is_pr=False):
    d = {"number": n, "title": title, "user": user(author), "created_at": created, "updated_at": updated, "state": state,
         "assignees": [user(a) for a in assignees], "closed_at": closed_at, "closed_by": user(closed_by) if closed_by else None}
    if is_pr:
        d["pull_request"] = {}
    return d


DATA = {
    LISTED: {
        "commits": [
            commit("Fix token refresh in auth middleware", "2026-12-18T14:00:00Z"),
            commit("Add retries to the client", "2026-12-10T09:00:00Z"),
        ],
        "pulls": [
            pr(44, "Speed up CI cache", ME, "2026-12-16T09:00:00Z", "2026-12-18T16:00:00Z"),
            pr(41, "Add OAuth login flow", ME, "2026-12-15T09:00:00Z", "2026-12-20T09:00:00Z", "closed", "2026-12-20T09:00:00Z", ME),
            pr(40, "Refactor billing page", "bob", "2026-12-14T09:00:00Z", "2026-12-18T11:00:00Z"),
        ],
        "reviews": {40: [{"user": user(ME), "state": "APPROVED", "submitted_at": "2026-12-18T11:00:00Z"}]},
        "comments": {44: [{"user": user("bob"), "created_at": "2026-12-18T15:00:00Z", "body": "Please add a cache-miss test"}]},
        "issues": [
            issue(50, "Login fails on Safari", "carol", "2026-12-12T09:00:00Z", "2026-12-17T09:00:00Z", assignees=[ME]),
            issue(51, "Docs typo", ME, "2026-12-18T08:00:00Z", "2026-12-19T08:00:00Z", "closed", closed_at="2026-12-19T08:00:00Z", closed_by=ME),
            issue(41, "Add OAuth login flow", ME, "2026-12-15T09:00:00Z", "2026-12-20T09:00:00Z", is_pr=True),
        ],
    },
    OTHER_LISTED: {
        "commits": [commit("Update landing page copy", "2026-12-19T10:00:00Z")],
        "pulls": [], "reviews": {}, "comments": {}, "issues": [],
    },
    SECRET: {
        "commits": [commit("Work on my secret hobby project", "2026-12-19T10:00:00Z")],
        "pulls": [pr(1, "Secret hobby PR", ME, "2026-12-19T10:00:00Z", "2026-12-19T10:00:00Z")],
        "reviews": {}, "comments": {}, "issues": [],
    },
}


class RateLimitedFake(Exception):
    pass


class FakeGitHub:
    """Callable with the same shape as `HttpFetch`. `page_size` forces pagination through Link headers."""

    def __init__(self, data=None, page_size=None, login=ME):
        self.data, self.page_size, self.login = data or DATA, page_size, login
        self.requests: list[str] = []

    async def __call__(self, path, params):
        u = urlparse(path)
        q = dict(parse_qsl(u.query)) | {k: str(v) for k, v in (params or {}).items()}
        self.requests.append(u.path)
        if u.path == "/user":
            return {"login": self.login}, {}
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/(commits|pulls|issues)(?:/(\d+)/(reviews|comments))?", u.path)
        if not m or m[1] not in self.data:
            raise AssertionError(f"unexpected GitHub request {u.path}")
        repo, kind, num, sub = m[1], m[2], m[3], m[4]
        d = self.data[repo]
        if sub:
            rows = d[sub].get(int(num), [])
        else:
            rows = list(d[kind])
            if kind == "commits" and "since" in q:
                rows = [r for r in rows if r["commit"]["author"]["date"] >= q["since"]]
            if kind == "issues" and "since" in q:
                rows = [r for r in rows if r["updated_at"] >= q["since"]]
        if kind == "issues" and "assignee" in q:
            rows = [r for r in rows if q["assignee"] in [a["login"] for a in r["assignees"]] and r["state"] == q.get("state", "open")]
        size = int(self.page_size or q.get("per_page", 30))
        page = int(q.get("page", 1))
        chunk = rows[(page - 1) * size: page * size]
        headers = {}
        if page * size < len(rows):
            headers["link"] = f'<https://api.github.com{u.path}?page={page + 1}>; rel="next"'
        return chunk, headers
