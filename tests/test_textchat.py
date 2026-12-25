import dataclasses

from saras.brain.llm import ScriptedLLM
from saras.brain.textchat import run_chat

UPDATE = "Yesterday: Ada finished the login fix.\nToday: Ada is on the API docs.\nBlockers: none"


async def test_chat_answers_typed_lines_quickly_and_through_the_brain(settings):
    settings = dataclasses.replace(settings, quick_answers=True)
    lines = iter(["Divya: Saras, what's the update?", "can she finish the docs by Friday?",
                  "What does Ada think of the new design, Saras?", "/quit"])
    out: list[str] = []

    def brain(system, prompt):
        if system.startswith("You check a reply"):
            return {"commits": False}
        return {"action": "speak", "reply": "Ada hasn't said; I'll pass that on."}

    async def read():
        return next(lines, None)

    record = await run_chat(settings, ScriptedLLM(brain), UPDATE, "", read, out.append)
    text = "\n".join(out)
    assert "Saras: Yesterday, Ada finished the login fix. Today, Ada is on the API docs. No blockers." in text
    assert "Saras: Good question. I'll pass that on to Ada Example and get back to you." in text  # the request, deferred at once
    assert "Saras: Good question, one sec." in text and "Saras: Ada hasn't said; I'll pass that on." in text
    assert record.transcript[1].speaker == "Divya"  # the last speaker carries over
    assert record.requests and "Friday" in record.requests[0].item
