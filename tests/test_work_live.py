"""Live Story 4 test: real GitHub and Gemini. Skipped unless SARAS_GITHUB_TOKEN, GEMINI_API_KEY and a test repo are set.

  SARAS_GITHUB_TOKEN, GEMINI_API_KEY, SARAS_TEST_GITHUB_REPO=owner/name
"""

import os
from datetime import UTC, datetime, timedelta

import pytest

from saras.brain.llm import GeminiLLM
from saras.settings import Owner
from saras.work.github import GitHubReader, HttpFetch
from saras.work.notes import NotesStore
from saras.work.update import write_update

NEEDED = ("SARAS_GITHUB_TOKEN", "GEMINI_API_KEY", "SARAS_TEST_GITHUB_REPO")
pytestmark = [pytest.mark.live, pytest.mark.skipif(not all(os.environ.get(k) for k in NEEDED), reason=f"needs {', '.join(NEEDED)}")]


async def test_live_update_from_real_github(tmp_path):
    fetch = HttpFetch(os.environ["SARAS_GITHUB_TOKEN"])
    llm = GeminiLLM(os.environ["GEMINI_API_KEY"], os.environ.get("SARAS_TEST_GEMINI_MODEL", "gemini-2.5-flash"))
    try:
        items = await GitHubReader(fetch, [os.environ["SARAS_TEST_GITHUB_REPO"]]).activity(datetime.now(UTC) - timedelta(days=14))
        store = NotesStore(tmp_path / "n.db")
        store.add("Today: review open work", now=datetime.now(UTC))
        draft = await write_update(llm, Owner(name="Test Owner"), items, store.recent(1), [])
    finally:
        await fetch.close()
        await llm.close()
    assert len(draft.text().split()) <= 80 and draft.blockers == "No blockers"
