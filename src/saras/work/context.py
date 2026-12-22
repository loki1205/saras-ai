"""The compact work context the brain sees: recent activity, notes and active blockers, kept under a size limit."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .github import Item
from .notes import Note

KIND_LABEL = {
    "commit": "commits", "pr_opened": "PRs opened", "pr_merged": "PRs merged", "pr_reviewed": "PRs reviewed",
    "pr_open": "PRs open", "issue_opened": "issues opened", "issue_closed": "issues closed",
    "issue_assigned": "issues assigned", "review_comment": "review comments received",
}
ITEM_LINE = {
    "commit": "committed: {t}", "pr_opened": "opened a PR: {t}", "pr_merged": "PR merged: {t}",
    "pr_reviewed": "reviewed a PR: {t}", "issue_opened": "opened an issue: {t}", "issue_closed": "closed an issue: {t}",
    "review_comment": "review comment on the PR \"{t}\": {d}",
}
# (days kept in full, titles kept in summaries, days commits are kept in full, characters kept of notes older than 3 days)
LEVELS = [(14, 5, 14, 600), (7, 5, 7, 400), (3, 3, 3, 200), (1, 0, 1, 120), (0, 0, 0, 80)]
CHARS_PER_TOKEN = 3.5  # a cautious estimate


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def build_context(items: list[Item], notes: list[Note], blockers: list[Note], now: datetime, time_zone: str = "UTC",
                  days: int = 14, max_tokens: int = 4000, repos: list[str] | tuple[str, ...] | None = None,
                  owner: str = "the owner") -> str:
    """Render the context. If `repos` is given, anything from another repo is dropped here as well."""
    if repos is not None:
        allowed = {r.lower() for r in repos}
        items = [i for i in items if i.repo.lower() in allowed]
    tz = ZoneInfo(time_zone)
    cutoff = now - timedelta(days=days)
    items = sorted((i for i in items if i.kind in ("pr_open", "issue_assigned") or i.at >= cutoff), key=lambda i: i.when, reverse=True)
    notes = [n for n in notes if n.created >= cutoff and not n.active_blocker]
    for level in LEVELS:
        text = _render(items, notes, blockers, now, tz, days, *level, owner=owner)
        if estimate_tokens(text) <= max_tokens:
            return text
    limit = int(max_tokens * CHARS_PER_TOKEN) - 40
    head, keep = _render(items, [], blockers, now, tz, days, *LEVELS[-1], owner=owner), ""
    # Last resort: keep the start (blockers and open work come first) and cut the rest.
    keep = head[:limit].rsplit("\n", 1)[0] + "\n(older items left out)"
    return keep


def _render(items, notes, blockers, now, tz, days, full_days, summary_titles, commit_days, note_chars, owner="the owner") -> str:
    out: list[str] = []
    out.append("## Active blockers (stay active until cleared)")
    out += [f"- {b.text} (noted {b.created.astimezone(tz):%a %d %b})" for b in blockers] or ["- none"]

    open_items = [i for i in items if i.kind in ("pr_open", "issue_assigned")]
    out.append("## Open work")
    seen = set()
    for i in open_items:
        k = (i.kind, i.repo, i.title)
        if k in seen:
            continue
        seen.add(k)
        what = "open PR" + (" (draft)" if i.detail == "draft" else "") if i.kind == "pr_open" else "assigned issue"
        out.append(f"- {what} in {i.repo}: {i.title}")
    if not seen:
        out.append("- none")

    out.append(f"## Notes from the last {days} days ({owner}'s own words; may hold wishes for meetings)")
    if not notes:
        out.append("- none")
    for n in notes:
        text = n.text if (now - n.created) <= timedelta(days=3) or len(n.text) <= note_chars else n.text[:note_chars].rstrip() + "..."
        flag = " [blocker, cleared]" if n.blocker else ""
        out.append(f"- {n.created.astimezone(tz):%a %d %b}{flag}: {text}")

    out.append(f"## GitHub activity, last {days} days, newest first")
    rest = [i for i in items if i.kind not in ("pr_open", "issue_assigned")]
    detailed, summarised = [], []
    for i in rest:
        age = now - i.at
        keep_days = commit_days if i.kind == "commit" else full_days
        (detailed if age <= timedelta(days=keep_days) else summarised).append(i)
    by_day: dict[str, list[Item]] = defaultdict(list)
    for i in detailed:
        by_day[f"{i.at.astimezone(tz):%a %d %b}"].append(i)
    for day, group in by_day.items():
        out.append(f"{day}:")
        for i in group:
            out.append("- " + ITEM_LINE[i.kind].format(t=i.title, d=i.detail) + f" [{i.repo}]")
    if summarised:
        out.append("Earlier:")
        counts: dict[str, list[Item]] = defaultdict(list)
        for i in summarised:
            counts[i.kind].append(i)
        for kind, group in counts.items():
            line = f"- {len(group)} {KIND_LABEL[kind]}"
            if summary_titles and kind != "commit":
                line += ": " + "; ".join(dict.fromkeys(g.title for g in group[:summary_titles]))
            out.append(line)
    if not rest:
        out.append("- none")
    return "\n".join(out)
