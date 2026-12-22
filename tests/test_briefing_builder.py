import json

from saras.brain.llm import LLMError, ScriptedLLM
from saras.briefing.builder import build_briefing
from saras.briefing.model import transcript_text
from tests.briefing_fixtures import sample_record

GOOD = {
    "summary": ["Standup: Ada's login fix is done.", "CI work continues today."],
    "needs_you": [
        {"line": 3, "who": "x", "ask": "Review the rollout plan by Friday", "quote": "review the rollout plan"},
        {"line": 99, "who": "x", "ask": "Invented ask", "quote": "nothing"},  # no such line: dropped
        {"line": 4, "who": "x", "ask": "Duplicate of the deferred question", "quote": "auth PR"},  # same line as a deferred item
    ],
    "action_items": [{"line": 3, "who": "Zed", "item": "Carol wants the rollout plan reviewed"},
                     {"line": 50, "who": "Bob", "item": "ghost"}],
    "glosses": [],
}


async def test_needs_you_has_deferred_and_requests_with_who(settings):
    b = await build_briefing(sample_record(), ScriptedLLM([GOOD]), settings)
    got = {(n.who, n.kind) for n in b.needs_you}
    assert ("Bob", "question") in got and ("Carol", "request") in got
    deferred = next(n for n in b.needs_you if n.kind == "question")
    assert deferred.quote == "Did the auth PR get merged?"


async def test_llm_items_must_map_to_a_transcript_line(settings):
    r = sample_record()
    b = await build_briefing(r, ScriptedLLM([GOOD]), settings)
    asks = [n.ask for n in b.needs_you]
    assert "Invented ask" not in asks and "Duplicate of the deferred question" not in asks
    assert "Review the rollout plan by Friday" in asks
    extra = next(n for n in b.needs_you if n.ask.startswith("Review"))
    assert extra.who == "Carol" and extra.line == 3  # speaker taken from the record, not from Gemini
    assert [a.who for a in b.action_items] == ["Carol"] and len(b.action_items) == 1


async def test_nothing_needs_you_when_record_is_empty(settings):
    b = await build_briefing(sample_record(empty=True), ScriptedLLM([{"summary": ["Short call."]}]), settings)
    assert b.needs_you == [] and b.summary == ["Short call."]


async def test_hindi_quote_gets_a_gloss(settings):
    r = sample_record(hindi=True)
    reply = {"summary": ["Carol asked for the report."], "action_items": [],
             "needs_you": [{"known": 1, "line": 5, "ask": "x", "quote": "शुक्रवार तक रिपोर्ट"}],
             "glosses": [{"line": 5, "gloss": "Can you send the report by Friday?"}]}
    b = await build_briefing(r, ScriptedLLM([reply]), settings)
    item = next(n for n in b.needs_you if n.who == "Carol")
    assert item.line == 5 and item.quote == "शुक्रवार तक रिपोर्ट"
    assert item.gloss == "Can you send the report by Friday?"
    assert len(b.needs_you) == 2  # linked to the known request, not duplicated


async def test_failure_still_produces_a_briefing(settings):
    llm = ScriptedLLM([LLMError("down"), "not json"])
    b = await build_briefing(sample_record(), llm, settings)
    assert b.summary == [] and b.notes and len(b.needs_you) == 2 and len(llm.calls) == 2


async def test_footer_and_cost(settings):
    b = await build_briefing(sample_record(), ScriptedLLM([GOOD]), settings)
    f = b.footer
    assert f.title == "Daily standup" and f.duration == "15 min" and f.participants == ["Bob", "Carol"]
    assert f.gpu_minutes == 15.0 and f.gpu_usd == round(15 / 60 * settings.gpu_hourly_usd, 2)
    assert f.gemini_usd > 0.0041


def test_transcript_file_marks_saras_and_keeps_language(settings):
    t = transcript_text(sample_record(hindi=True), settings)
    assert "शुक्रवार" in t
    assert ">> SARAS" in t and "[answer]" in t and "[chime-in]" in t
    lines = [ln for ln in t.splitlines() if ln.startswith("[")]
    assert lines == sorted(lines, key=lambda ln: ln[1:6])  # in time order
    assert "[00:20] Carol: Ada should review" in t


async def test_briefing_says_when_the_owner_was_present(settings):
    from saras.brain.llm import ScriptedLLM
    from saras.briefing.builder import build_briefing
    from tests.briefing_fixtures import sample_record

    rec = sample_record()
    rec.presence = [{"at": 3.0, "owner_present": True}]
    b = await build_briefing(rec, ScriptedLLM([{"summary": ["x"]}]), settings)
    assert any("only took notes" in n for n in b.notes)
