import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from saras.demo import DEFAULT_SCRIPT, DemoError, Director, Script, Actor, Line, actor_settings, load_script

ROOT = Path(__file__).parents[1]


def test_the_shipped_script_loads_with_the_owners_name():
    s = load_script(ROOT / DEFAULT_SCRIPT, "Ada")
    assert [a.name for a in s.actors] == ["Priya", "Arjun"]
    assert any("over to you" in ln.text for ln in s.lines)
    assert all("{owner}" not in ln.text for ln in s.lines)
    assert sum(ln.wait_for_saras for ln in s.lines) >= 4 and all(ln.who != "you" for ln in s.lines)


def test_unknown_speakers_are_refused(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text('[[actor]]\nname = "Priya"\n[[line]]\nwho = "Bob"\nsay = "hi"\n', encoding="utf-8")
    with pytest.raises(DemoError, match="unknown speaker"):
        load_script(p, "Ada")


def test_each_teammate_gets_its_own_audio_port(settings):
    a, b = actor_settings(settings, 0), actor_settings(settings, 1)
    assert (a.realtime_port, b.realtime_port) == (settings.realtime_port + 1, settings.realtime_port + 2)
    assert a.realtime_public_url.endswith(f":{a.realtime_port}")


async def test_director_waits_for_saras_after_questions():
    said, events = [], []

    class Handle:
        async def wait(self):
            return None

    class Bot:
        def __init__(self, name):
            self.name = name

        async def speak(self, pcm):
            events.append(("bot", self.name))
            if self.name == "Priya":  # Saras answers Priya's question a moment later
                async def answer():
                    await asyncio.sleep(0.05)
                    said.append("answer")
                    events.append(("saras",))
                asyncio.ensure_future(answer())
            return Handle()

    attendant = SimpleNamespace(_speaking=False, _tasks=set(), is_self=lambda n: False)
    import asyncio as _a
    attend = SimpleNamespace(attendant=attendant, record=SimpleNamespace(said=said, transcript=[]),
                             session=SimpleNamespace(closed=_a.Event()))
    script = Script([Actor("Priya"), Actor("Arjun")],
                    [Line("Priya", "Saras, update?", wait_for_saras=True), Line("Arjun", "Thanks.", pause_s=0)],
                    voices={"0": [b""], "1": [b""]})
    await Director(script, {"Priya": Bot("Priya"), "Arjun": Bot("Arjun")}, attend, "Ada", answer_timeout=2).run()
    assert events == [("bot", "Priya"), ("saras",), ("bot", "Arjun")]


def test_voice_falls_back_to_one_that_is_installed():
    from saras.demo import pick_say_voice
    assert pick_say_voice(("Veena", "Samantha"), {"Samantha", "Daniel"}) == "Samantha"
    assert pick_say_voice(("Veena",), {"Daniel"}) == ""
    s = load_script(ROOT / DEFAULT_SCRIPT, "Ada")
    assert s.actors[0].say_voice[0] == "Veena" and len(s.actors[0].say_voice) > 1


async def test_teammate_bots_skip_captions_and_recording(fake, make_adapter):
    from saras.types import JoinMode
    a = await make_adapter()
    a.bot_name, a.lightweight = "Priya", True
    await a.join("https://meet.google.com/abc-defg-hij", JoinMode.GUEST)
    p = fake.last_bot.payload
    assert p["bot_name"] == "Priya"
    assert p["transcription_settings"] == {"enabled": False} and p["recording_settings"] == {"format": "none"}
    await a.leave()
