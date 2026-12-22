from saras.brain.llm import ScriptedLLM
from saras.briefing.builder import build_briefing
from saras.briefing.render import subject, to_html, to_text
from tests.briefing_fixtures import sample_record


async def test_subject_counts_needs(settings):
    b = await build_briefing(sample_record(), ScriptedLLM([{"summary": ["x"]}]), settings)
    assert subject(b) == "Saras: Daily standup · 2 need you"
    b = await build_briefing(sample_record(empty=True), ScriptedLLM([{"summary": ["x"]}]), settings)
    assert subject(b) == "Saras: Daily standup · nothing needs you"


async def test_sections_in_order_and_empty_ones_left_out(settings):
    b = await build_briefing(sample_record(), ScriptedLLM([{"summary": ["Fixed login."]}]), settings)
    for text, marks in ((to_text(b), ["NEEDS YOU", "SUMMARY", "WHAT SARAS SAID", "--"]),
                        (to_html(b), ["Needs you", "Summary", "What Saras said", "<hr>"])):
        pos = [text.index(m) for m in marks]
        assert pos == sorted(pos)
        assert "action items" not in text.lower()  # none mentioned: section left out
    t = to_text(b)
    assert "Bob: Did the auth PR get merged?" in t and "Carol: Send the report by Friday" in t
    assert "why: the deploy came up" in t and "15 min" in t


async def test_empty_needs_you_still_shows(settings):
    b = await build_briefing(sample_record(empty=True), ScriptedLLM([{}]), settings)
    assert "Nothing needs you." in to_text(b) and "Nothing needs you." in to_html(b)
    assert "SUMMARY" not in to_text(b)


async def test_html_is_escaped(settings):
    r = sample_record()
    r.deferred[0].item = "<script>alert(1)</script>"
    b = await build_briefing(r, ScriptedLLM([{}]), settings)
    assert "<script>" not in to_html(b) and "&lt;script&gt;" in to_html(b)
