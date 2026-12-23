import dataclasses
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from saras.brain.llm import LLMError, ScriptedLLM
from saras.work.notes import NotesStore
from saras.work.github import GitHubReader
from saras.work.prepare import parse_for, prepare, prepare_for, work_context
from saras.work.update import Draft, is_edited, limit_words, read_update, strip_numbers
from tests.fake_github import LISTED, OTHER_LISTED, SECRET, FakeGitHub

TZ = ZoneInfo("Europe/Oslo")
MON = datetime(2026, 12, 21, 9, 0, tzinfo=TZ)  # a Monday
TUE = datetime(2026, 12, 22, 9, 0, tzinfo=TZ)


@pytest.fixture
def cfg(settings):
    return dataclasses.replace(settings, github_repos=(LISTED, OTHER_LISTED), update_path=settings.state_dir / "update.md")


@pytest.fixture
def store(tmp_path):
    s = NotesStore(tmp_path / "n.db")
    yield s
    s.close()


def reader(cfg, fake=None):
    return GitHubReader(fake or FakeGitHub(), cfg.github_repos, "ada-e")


def llm_says(**parts):
    d = {"yesterday": "Ada merged the OAuth login work and reviewed the billing page change.",
         "today": "Ada is continuing the CI cache speed-up.", "blockers": "No blockers"} | parts
    return ScriptedLLM(lambda s, p: d)


def body(prep):
    return read_update(prep.path)


async def test_monday_update_covers_friday_to_sunday(cfg, store):
    llm = llm_says()
    prep = await prepare(cfg, reader(cfg), store, llm, now=MON, path=cfg.update_path)
    prompt = llm.calls[0][1]
    assert "Fix token refresh in auth middleware" in prompt  # Friday
    assert "Add OAuth login flow" in prompt  # merged Sunday
    assert "Add retries to the client" not in prompt  # the week before
    assert prep.written and "Yesterday:" in body(prep) and "Today:" in body(prep) and "Blockers:" in body(prep)
    assert "Prepared by Saras" in prep.text and "GitHub items" in prep.text  # header shows when and from what


async def test_tuesday_window_is_just_monday(cfg, store):
    llm = llm_says()
    await prepare(cfg, reader(cfg), store, llm, now=TUE, path=cfg.update_path)
    assert "Fix token refresh in auth middleware" not in llm.calls[0][1]  # Friday is out of range


async def test_other_repos_never_in_the_update(cfg, store):
    fake = FakeGitHub()
    llm = llm_says()
    await prepare(cfg, reader(cfg, fake), store, llm, now=MON, path=cfg.update_path)
    assert "secret" not in llm.calls[0][1].lower() and not any("personal-secret" in r for r in fake.requests)


async def test_active_blocker_shows_until_cleared(cfg, store):
    b = store.add("blocked on the API keys from infra", blocker=True, now=MON - timedelta(days=10))
    llm = llm_says(blockers="Ada is blocked on the API keys from infra.")
    p = await prepare(cfg, None, store, llm, now=MON, path=cfg.update_path)
    assert "Blockers: Ada is blocked on the API keys from infra." in body(p)
    assert "blocked on the API keys from infra" in llm.calls[0][1]
    store.clear(b.id, now=MON)
    # Even if the model still talks about the blocker, code writes "No blockers" once none is active.
    p = await prepare(cfg, None, store, llm, now=MON, path=cfg.update_path, force=True)
    assert "Blockers: No blockers" in body(p)


async def test_with_no_today_note_the_prompt_asks_for_open_work(cfg, store):
    llm = llm_says()
    await prepare(cfg, reader(cfg), store, llm, now=MON, path=cfg.update_path)
    p = llm.calls[0][1]
    assert "There are no notes to plan today from" in p
    assert "[pr_open] Speed up CI cache" in p and "[issue_assigned] Login fails on Safari" in p
    store.add("Today: finish the invoice export", now=MON - timedelta(hours=2))
    llm = llm_says()
    await prepare(cfg, reader(cfg), store, llm, now=MON, path=cfg.update_path, force=True)
    assert "There are notes to plan today from" in llm.calls[0][1] and "finish the invoice export" in llm.calls[0][1]


async def test_fallback_when_llm_is_down_uses_open_prs(cfg, store):
    llm = ScriptedLLM([LLMError("down")])
    p = await prepare(cfg, reader(cfg), store, llm, now=MON, path=cfg.update_path)
    t = body(p)
    assert "Ada Example merged Add OAuth login flow" in t
    assert "Ada Example is continuing Speed up CI cache." in t and "No blockers" in t


async def test_first_person_or_empty_output_falls_back(cfg, store):
    llm = llm_says(yesterday="I merged the OAuth login work.")
    t = body(await prepare(cfg, reader(cfg), store, llm, now=MON, path=cfg.update_path))
    assert " I " not in f" {t} " and "Ada Example" in t


async def test_update_is_short_third_person_and_without_numbers(cfg, store):
    long = " ".join(f"Ada did thing number {i} on PR #{i}." for i in range(40))
    llm = llm_says(yesterday=long + " (PR #41)", today="Ada continues issue 50 and pull request #44.")
    t = body(await prepare(cfg, reader(cfg), store, llm, now=MON, path=cfg.update_path))
    assert len(t.split()) <= 80
    assert "#" not in t and "PR 4" not in t and "issue 50" not in t
    assert "Today: Ada continues" in t


def test_number_stripping_and_word_limit():
    assert strip_numbers("Ada merged PR #41 (#42) and closed issue 7.") == "Ada merged and closed."
    d = limit_words(Draft("One two three four five. " * 20, "Six seven eight.", "No blockers"))
    assert len(d.text().split()) <= 80 and d.blockers == "No blockers"


async def test_edited_update_is_kept_and_spoken(cfg, store):
    p = await prepare(cfg, None, store, llm_says(), now=MON, path=cfg.update_path)
    assert not is_edited(p.path)
    p.path.write_text(p.path.read_text().replace("continuing the CI cache", "swimming in the CI cache"), encoding="utf-8")
    assert is_edited(p.path)
    llm = llm_says(today="SOMETHING ELSE")
    again = await prepare(cfg, None, store, llm, now=MON + timedelta(hours=1), path=cfg.update_path)
    assert again.kept_edit and not again.written and llm.calls == []
    assert "swimming in the CI cache" in read_update(p.path)  # what Saras speaks
    forced = await prepare(cfg, None, store, llm, now=MON, path=cfg.update_path, force=True)
    assert forced.written and "SOMETHING ELSE" in body(forced)


async def test_old_edited_update_is_backed_up_and_replaced(cfg, store):
    p = await prepare(cfg, None, store, llm_says(), now=MON, path=cfg.update_path)
    p.path.write_text(p.path.read_text() + "\nmy edit\n", encoding="utf-8")
    again = await prepare(cfg, None, store, llm_says(today="Fresh."), now=TUE, path=cfg.update_path)
    assert again.written and "Fresh." in body(again)
    assert "my edit" in p.path.with_suffix(".md.bak").read_text(encoding="utf-8")


async def test_handwritten_update_without_header_is_kept(cfg, store):
    cfg.update_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.update_path.write_text("Finished the login fix. Working on CI today.\n", encoding="utf-8")
    r = await prepare(cfg, None, store, llm_says(), now=MON, path=cfg.update_path)
    assert r.kept_edit and read_update(cfg.update_path) == "Finished the login fix. Working on CI today."


async def test_github_down_still_writes_from_notes(cfg, store):
    async def boom(path, params):
        from saras.work.github import GitHubError
        raise GitHubError("GitHub request failed")

    store.add("Planning the invoice export today", now=MON - timedelta(hours=1))
    p = await prepare(cfg, GitHubReader(boom, cfg.github_repos, "ada-e"), store, llm_says(), now=MON, path=cfg.update_path)
    assert p.written and not p.github_ok and "could not be reached" in p.text


def test_parse_for():
    assert parse_for("10:30", MON) == MON.replace(hour=10, minute=30)
    assert parse_for("08:00", MON) == MON.replace(hour=8, minute=0) + timedelta(days=1)  # already passed
    assert parse_for("2026-12-21T14:00", MON).hour == 14
    with pytest.raises(ValueError):
        parse_for("soon", MON)


async def test_prepare_for_waits_until_an_hour_before(cfg, store):
    slept = []

    async def sleep(s):
        slept.append(s)

    meeting = MON.replace(hour=11, minute=0)
    p = await prepare_for(cfg, None, store, llm_says(), meeting, now=MON, sleep=sleep, say=lambda m: None, path=cfg.update_path)
    assert slept == [3600.0] and p.written  # 09:00 -> 10:00
    slept.clear()
    await prepare_for(cfg, None, store, llm_says(), MON.replace(hour=9, minute=30), now=MON, sleep=sleep, say=lambda m: None,
                      path=cfg.update_path, force=True)
    assert slept == []  # less than an hour away: prepare right now


async def test_work_context_for_the_brain(cfg, store):
    store.add("if the deploy comes up, say infra is blocking it", now=MON - timedelta(days=1))
    store.add("waiting on signing certificate", blocker=True, now=MON - timedelta(days=3))
    text = await work_context(cfg, reader(cfg), store, now=MON)
    assert "PR merged: Add OAuth login flow" in text
    assert "if the deploy comes up, say infra is blocking it" in text and "waiting on signing certificate" in text
    assert "secret" not in text.lower()
