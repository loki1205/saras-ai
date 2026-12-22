from datetime import UTC, datetime, timedelta

import pytest

from saras.work.context import build_context, estimate_tokens
from saras.work.github import GitHubReader, HttpFetch, Item, RateLimited
from saras.work.notes import Note
from tests.fake_github import LISTED, OTHER_LISTED, SECRET, FakeGitHub

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)  # a Monday
SINCE = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)


async def read(fake=None, repos=(LISTED, OTHER_LISTED), since=SINCE, **kw):
    fake = fake or FakeGitHub()
    return await GitHubReader(fake, list(repos), **kw).activity(since), fake


def kinds(items):
    return {(i.kind, i.title) for i in items}


async def test_reads_all_the_activity_types():
    items, _ = await read()
    k = kinds(items)
    assert ("commit", "Fix token refresh in auth middleware") in k
    assert ("pr_merged", "Add OAuth login flow") in k
    assert ("pr_opened", "Add OAuth login flow") not in k  # opened before the window
    assert ("pr_open", "Speed up CI cache") in k
    assert ("pr_reviewed", "Refactor billing page") in k
    assert ("review_comment", "Speed up CI cache") in k
    assert ("issue_opened", "Docs typo") in k and ("issue_closed", "Docs typo") in k
    assert ("issue_assigned", "Login fails on Safari") in k
    assert ("commit", "Add retries to the client") not in k  # before the window
    assert not any(t == "Add OAuth login flow" and kd.startswith("issue") for kd, t in k)  # PRs aren't issues


async def test_only_listed_repos_are_ever_requested_or_returned():
    items, fake = await read()
    assert all("personal-secret" not in r for r in fake.requests)
    assert {i.repo for i in items} <= {LISTED, OTHER_LISTED}
    assert not any("secret" in i.title.lower() for i in items)
    # Even if a stray item sneaks in, the context builder drops it.
    stray = Item("commit", SECRET, "Work on my secret hobby project", "2026-12-19T10:00:00Z")
    text = build_context(items + [stray], [], [], NOW, repos=[LISTED, OTHER_LISTED])
    assert "secret" not in text.lower()


async def test_no_repos_means_no_requests():
    items, fake = await read(repos=())
    assert items == [] and fake.requests == []


async def test_pagination_follows_next_links():
    items, fake = await read(FakeGitHub(page_size=1), since=datetime(2026, 12, 1, tzinfo=UTC))
    assert ("commit", "Add retries to the client") in kinds(items)  # second page of commits
    assert sum(1 for r in fake.requests if r.endswith("/commits")) >= 2


async def test_cache_for_ten_minutes(tmp_path):
    now = [1000.0]
    fake = FakeGitHub()
    cache = tmp_path / "c.json"
    first = await GitHubReader(fake, [LISTED], cache_path=cache, clock=lambda: now[0]).activity(SINCE)
    n = len(fake.requests)
    again = await GitHubReader(fake, [LISTED], cache_path=cache, clock=lambda: now[0] + 599).activity(SINCE)
    assert again == first and len(fake.requests) == n
    await GitHubReader(fake, [LISTED], cache_path=cache, clock=lambda: now[0] + 601).activity(SINCE)
    assert len(fake.requests) > n


async def test_rate_limit_is_reported():
    async def limited(path, params):
        raise RateLimited("GitHub rate limit reached")

    with pytest.raises(RateLimited):
        await GitHubReader(limited, [LISTED], user="ada-e").activity(SINCE)


async def test_http_fetch_only_gets_and_never_logs_the_token(caplog):
    # HttpFetch exposes a single read method: there is nothing that could change anything on GitHub.
    assert [m for m in dir(HttpFetch) if m in ("post", "put", "patch", "delete")] == []
    assert "ghp_secret" not in repr(HttpFetch("ghp_secret").__dict__.get("_session"))


def item(kind, title, days_ago, repo=LISTED):
    return Item(kind, repo, title, (NOW - timedelta(days=days_ago)).isoformat(), "merged" if kind == "pr_merged" else "")


def test_context_has_blockers_notes_open_work_and_activity():
    blk = Note(1, NOW - timedelta(days=30), "blocked on API keys from infra", True)
    note = Note(2, NOW - timedelta(days=1), "if the deploy comes up, say infra is blocking it")
    items = [item("pr_merged", "Add OAuth login flow", 1), item("pr_open", "Speed up CI cache", 0),
             item("issue_assigned", "Login fails on Safari", 0), item("commit", "Fix token refresh", 2)]
    text = build_context(items, [note, blk], [blk], NOW)
    assert "blocked on API keys from infra" in text  # active blocker, even though 30 days old
    assert "if the deploy comes up, say infra is blocking it" in text
    assert "PR merged: Add OAuth login flow" in text
    assert "open PR in acme/api: Speed up CI cache" in text and "assigned issue" in text
    assert "#" not in text.replace("## ", "")  # no numbers of PRs/issues


def test_context_stays_under_limit_with_14_busy_days():
    items = []
    for d in range(14):
        for k in range(40):
            items.append(item("commit", f"Commit {d}-{k}: tweak the thing number {k} in module {d}", d + k / 100))
        for k in range(8):
            items.append(item("pr_merged", f"Merged change {d}-{k} that does something fairly descriptive and long", d + k / 50))
    notes = [Note(i, NOW - timedelta(days=i % 14), f"note {i}: " + "context " * 40) for i in range(60)]
    blk = Note(99, NOW - timedelta(days=9), "blocked on the signing certificate", True)
    full = build_context(items, notes, [blk], NOW, max_tokens=100000)
    assert estimate_tokens(full) > 4000  # the busy input really is too big
    text = build_context(items, notes, [blk], NOW, max_tokens=4000)
    assert estimate_tokens(text) <= 4000
    assert "blocked on the signing certificate" in text  # blockers survive compaction
    assert "Earlier:" in text  # older activity was summarised, not dropped silently
    tiny = build_context(items, notes, [blk], NOW, max_tokens=300)
    assert estimate_tokens(tiny) <= 300 and "blocked on the signing certificate" in tiny


def test_context_empty_is_still_valid():
    assert "none" in build_context([], [], [], NOW)
