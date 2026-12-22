"""Story 4 scenarios: the brain answers from the work context built from (fake) GitHub and the notes store."""

import dataclasses
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from saras.work.github import GitHubReader
from saras.work.notes import NotesStore
from saras.work.prepare import work_context
from tests.fake_github import LISTED, OTHER_LISTED, FakeGitHub
from tests.test_scenarios import Room

MON = datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Europe/Oslo"))


async def context(settings, tmp_path, notes=()):
    cfg = dataclasses.replace(settings, github_repos=(LISTED, OTHER_LISTED))
    store = NotesStore(tmp_path / "n.db")
    for text, blocker in notes:
        store.add(text, blocker, now=MON - timedelta(days=1))
    return await work_context(cfg, GitHubReader(FakeGitHub(), cfg.github_repos, "ada-e"), store, now=MON)


def reads_context(system, prompt):
    """A stand-in for the model: answers from the work context section of the prompt only."""
    if system.startswith("You check a reply"):
        return {"commits": False}
    ctx = prompt.split("work context", 1)[1] if "work context" in prompt else ""
    last = prompt.split("## Transcript so far (latest last)\n")[1].split("\n\nChoose")[0].splitlines()[-1]
    if "auth PR" in last:
        if "PR merged: Add OAuth login flow" in ctx:
            return {"action": "speak", "reply": "Yes, Ada Example merged the OAuth login PR over the weekend."}
        return {"action": "speak", "reply": "Not yet, the OAuth login PR has not merged."}
    return {"action": "silent"}


async def test_did_the_auth_pr_get_merged_is_answered_from_the_work_context(owner, settings, tmp_path):
    room = Room(owner, {}, update="", notes="", context=await context(settings, tmp_path))
    room.llm.script = reads_context
    await room.hear("Bob", "Did the auth PR get merged?")
    assert room.spoken == ["Yes, Ada Example merged the OAuth login PR over the weekend."]


async def test_the_answer_changes_when_the_work_context_says_it_did_not_merge(owner):
    room = Room(owner, {}, update="", notes="", context="## Open work\n- open PR in acme/api: Add OAuth login flow\n")
    room.llm.script = reads_context
    await room.hear("Bob", "Did the auth PR get merged?")
    assert room.spoken == ["Not yet, the OAuth login PR has not merged."]


async def test_a_note_with_a_wish_reaches_the_brain(owner, settings, tmp_path):
    ctx = await context(settings, tmp_path, [("if the deploy comes up, say infra is blocking it", False),
                                              ("waiting on the signing certificate", True)])
    room = Room(owner, {"deploy": {"action": "chime_in", "reply": "Infra is blocking the deploy.", "reason": "note says to",
                                   "confidence": 0.9}}, update="", notes="", context=ctx)
    await room.hear("Bob", "What's the state of the deploy?")
    prompt = room.llm.calls[0][1]
    assert "if the deploy comes up, say infra is blocking it" in prompt and "waiting on the signing certificate" in prompt
    assert "Loknath" not in prompt and room.spoken == ["Infra is blocking the deploy."]
    assert "work context" in room.llm.calls[0][1]


async def test_unlisted_repo_activity_never_reaches_the_brain(owner, settings, tmp_path):
    room = Room(owner, {}, update="", notes="", context=await context(settings, tmp_path))
    await room.hear("Bob", "What did you work on over the weekend?")
    assert "secret" not in room.llm.calls[0][1].lower() and "personal-secret" not in room.llm.calls[0][1]
