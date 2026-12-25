"""End-to-end rehearsal of the shipped demo script in a simulated meeting with real-world timing
(late captions, a drifting audio clock, Saras's own voice coming back). Every question must be answered."""

import asyncio
import dataclasses
import re
from pathlib import Path

import pytest

from saras.brain.attend import Attend
from saras.brain.llm import ScriptedLLM
from saras.demo import DEFAULT_SCRIPT, Director, load_script, wait_until
from saras.types import JoinMode
from saras.sim import Lines, SimActor, SimMeeting, SimSpeech

ROOT = Path(__file__).parents[1]
UPDATE = ("Yesterday: Ada finished the login fix and it is now merged.\n"
          "Today: Ada is working on the API docs.\n"
          "Blockers: Waiting on API keys from Divya.")


def brain(system: str, prompt: str):
    if system.startswith("You check a reply"):
        return {"commits": False}
    m = re.search(r"## Transcript so far \(latest last\)\n(.*?)\n\nChoose", prompt, re.S)
    latest = m.group(1).strip().splitlines()[-1].lower() if m else ""
    if "login fix go" in latest:
        return {"action": "speak", "reply": "The login fix went well: it is done and merged."}
    if "update" in latest:
        return {"action": "speak", "reply": "Yesterday, Ada finished the login fix.", "gave_update": True}
    return {"action": "silent"}


@pytest.mark.timeout(300)
@pytest.mark.parametrize("caption_delay,drift,audio_delay", [(1.8, -20.0, 0.0), (2.6, -35.0, 0.8)])
async def test_the_demo_script_is_answered_in_full(settings, tmp_path, caption_delay, drift, audio_delay):
    settings = dataclasses.replace(settings, quick_answers=True, quick_acknowledge=True)
    owner = settings.owner.name
    script = load_script(ROOT / DEFAULT_SCRIPT, owner)
    for i, ln in enumerate(script.lines):
        script.voices[str(i)] = [ln.text.encode()]
    lines = Lines()
    meeting = SimMeeting(settings.owner.bot_display_name, owner, [a.name for a in script.actors], lines,
                         caption_delay=caption_delay, audio_drift_s=drift, audio_delay_s=audio_delay)
    speech = SimSpeech(lines, mishear={"Saras": "Sarah's", "Ada": "Aida"} if audio_delay else {})
    attend = Attend(meeting, speech, ScriptedLLM(brain), settings, update=UPDATE, meetings_dir=tmp_path / "m",
                    speak_anyway=True)
    run = asyncio.create_task(attend.run("https://meet.google.com/abc-defg-hij", JoinMode.GUEST))
    await asyncio.wait_for(attend.session.joined.wait(), 5)
    await wait_until(lambda: attend.attendant._intro_spoken and not attend.attendant._speaking, 30)
    await wait_until(lambda: attend._prefetch_task is not None and attend._prefetch_task.done(), 30)
    await asyncio.sleep(1.0)

    actors = {a.name: SimActor(meeting, a.name) for a in script.actors}
    director = Director(script, actors, attend, owner, answer_timeout=12,
                        you=lambda text: meeting.say_line(owner, text))
    await director.run()
    await asyncio.sleep(2)
    await attend.session.close("rehearsal over")
    record = await asyncio.wait_for(run, 10)

    said = [s.text for s in record.said if s.kind != "introduction"]
    assert director.missed == [], f"unanswered: {director.missed}\nsaid: {said}"
    joined = " | ".join(said)
    assert "Yesterday," in joined            # the update
    assert "Blockers:" in joined             # anything blocking
    assert "Today," in joined                # working on today
    assert "pass that on to" in joined     # by Friday: deferred, never promised
    assert "login fix went well" in joined   # the brain's own answer
    assert not any(s.interrupted for s in record.said), "Saras cut itself off"
    # Saras's own voice is always recognised as its own, and everyone else ends up with the right name
    for u in record.transcript:
        if u.text == "(Saras's own voice)":
            assert u.speaker == settings.owner.bot_display_name, u
    names = {u.text: u.speaker for u in record.transcript}
    for ln in script.lines:
        if ln.text in names:
            assert names[ln.text] == (owner if ln.who == "you" else ln.who), (ln.text, names[ln.text])


test_the_demo_script_is_answered_in_full.async_limit = 280  # a whole standup, in real time


@pytest.mark.timeout(300)
async def test_saras_demo_rehearse_passes_with_the_shipped_script(settings, tmp_path, monkeypatch, capsys):
    from saras import demo
    settings = dataclasses.replace(settings, quick_answers=True, gemini_api_key="k")
    upd = tmp_path / "update.md"
    upd.write_text(UPDATE + "\n", encoding="utf-8")

    class FakeGemini(ScriptedLLM):
        def __init__(self, *a, **k):
            super().__init__(lambda system, prompt: {"action": "silent"} if "single word" in system else brain(system, prompt))

        async def close(self):
            pass
    monkeypatch.setattr("saras.brain.llm.GeminiLLM", FakeGemini)
    assert await demo.rehearse(settings, ROOT / DEFAULT_SCRIPT, upd) == 0
    out = capsys.readouterr().out
    assert "REHEARSAL PASSED" in out and "Saras: Blockers:" in out


test_saras_demo_rehearse_passes_with_the_shipped_script.async_limit = 280


async def test_preflight_names_every_problem_and_joins_nothing(settings, tmp_path, monkeypatch, capsys):
    from saras import demo
    bad = dataclasses.replace(settings, owner=dataclasses.replace(settings.owner, name="Your Name"), gemini_api_key="k",
                              attendee_api_key="")

    class Down(ScriptedLLM):
        def __init__(self, *a, **k):
            super().__init__([RuntimeError("Gemini returned 400: API key not valid")])

        async def close(self):
            pass
    monkeypatch.setattr("saras.brain.llm.GeminiLLM", Down)
    assert await demo.preflight(bad, tmp_path / "missing.md") is False
    out = capsys.readouterr().out
    assert "still the example" in out and "no update" in out and "Gemini does not answer" in out
    assert "ATTENDEE_API_KEY is not set" in out
