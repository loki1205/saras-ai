import json

import pytest
from aiohttp import web

from saras.brain.brain import Action, Brain, BrainState, DecisionError, parse_decision, system_prompt
from saras.brain.cost import CostTracker, MeteredLLM
from saras.brain.guards import ChimeGuard, CommitmentChecker, deferral, limit_sentences, looks_like_commitment
from saras.brain.llm import GeminiLLM, LLMError, LLMResult, ScriptedLLM
from saras.brain.record import MeetingRecord, Said
from saras.settings import load_settings
from saras.speech.types import Utterance


def rec(owner):
    r = MeetingRecord(url="https://meet.google.com/abc-defg-hij", owner=owner.name)
    r.add_utterance(Utterance("Bob", "Ada, what is your update?", "en", 65, 68))
    return r


# ---- parsing and retries -------------------------------------------------------

def test_parse_each_action_and_code_fences():
    assert parse_decision('{"action":"silent"}').action is Action.SILENT
    d = parse_decision('```json\n{"action":"chime-in","reply":"Infra is blocking it.","reason":"deploy came up","confidence":0.9}\n```')
    assert d.action is Action.CHIME_IN and d.reason == "deploy came up" and d.confidence == 0.9
    d = parse_decision('{"action":"defer","logged_item":"Can Ada do X?"}')
    assert d.action is Action.DEFER and d.logged_item == "Can Ada do X?"
    assert parse_decision('{"action":"speak","reply":"Hi.","gave_update":true}').gave_update is True


@pytest.mark.parametrize("bad", ["nope", '"x"', '{"action":"dance"}', '{"action":"speak"}', "[1,2]"])
def test_parse_rejects_malformed(bad):
    with pytest.raises(DecisionError):
        parse_decision(bad)


async def test_malformed_output_is_retried_then_succeeds(owner):
    llm = ScriptedLLM(["not json", '{"action":"speak"}', {"action": "speak", "reply": "Ada is on it."}])
    d = await Brain(llm, owner).decide(rec(owner), BrainState())
    assert d.action is Action.SPEAK and len(llm.calls) == 3
    assert "invalid" in llm.calls[1][1]


async def test_never_parsing_or_llm_down_means_silent(owner):
    llm = ScriptedLLM(default="garbage")
    assert (await Brain(llm, owner, retries=1).decide(rec(owner), BrainState())).action is Action.SILENT
    assert len(llm.calls) == 2
    down = ScriptedLLM([LLMError("down")])
    assert (await Brain(down, owner).decide(rec(owner), BrainState())).action is Action.SILENT


async def test_prompt_carries_rules_update_notes_transcript_and_state(owner):
    llm = ScriptedLLM()
    r = rec(owner)
    r.said.append(Said("Ada finished login.", "speak"))
    await Brain(llm, owner, update="Finished login fix.", notes="If deploy comes up, say infra is blocking it.").decide(
        r, BrainState(chime_ins_left=2, update_given=True))
    system, prompt = llm.calls[0]
    assert "third person" in system and "3 sentences" in system and "English only" in system
    assert "NEVER accept or promise" in system and "Ada, Ada E" in system and "Ada Example" in system
    assert "Finished login fix." in prompt and "infra is blocking it" in prompt
    assert "Bob: Ada, what is your update?" in prompt and "Ada finished login." in prompt
    assert "Chime-ins left: 2" in prompt and "already given: yes" in prompt


def test_transcript_window_marks_language(owner):
    r = rec(owner)
    r.add_utterance(Utterance("Priya", "नमस्ते", "hi", 70, 72))
    assert "[01:10] Priya (hi): नमस्ते" in r.window()
    assert len(r.window(1).splitlines()) == 1


# ---- guards -------------------------------------------------------------------

def test_limit_sentences():
    assert limit_sentences("One. Two. Three. Four.", 3) == "One. Two. Three."
    assert limit_sentences("One. Two.", 1) == "One."


def test_chime_guard_limits(owner):
    g = ChimeGuard(3)
    ok = parse_decision('{"action":"chime_in","reply":"x.","reason":"r","confidence":0.9}')
    assert g.check(ok) is None
    assert g.check(parse_decision('{"action":"chime_in","reply":"x.","reason":"r","confidence":0.3}'))
    assert g.check(parse_decision('{"action":"chime_in","reply":"x.","confidence":0.9}')) == "no reason given"
    for _ in range(3):
        g.used_one()
    assert g.check(ok) == "chime-in limit reached" and g.left == 0
    assert g.trim("A. B. C.") == "A. B."


@pytest.mark.parametrize("reply", [
    "Yes, Ada can have it done by Friday.", "Sure, that works for Ada.", "I'll take that on.",
    "Ada will get it done tomorrow.", "Agreed, we can ship it Monday.", "Consider it done.",
    "Sounds good, Ada will review it.", "He'll have it ready by end of day.",
])
def test_commitments_are_caught_in_code(reply):
    assert looks_like_commitment(reply)


@pytest.mark.parametrize("reply", [
    "Ada finished the login fix yesterday.", "Ada is working on the CI pipeline and the API keys are blocked on infra.",
    "I'll pass that to Ada.", "The pull request was merged this morning.",
])
def test_status_is_not_a_commitment(reply):
    assert not looks_like_commitment(reply)


async def test_llm_check_catches_what_the_code_misses():
    llm = ScriptedLLM([{"commits": True}, {"commits": False}, "garbage"])
    c = CommitmentChecker(llm)
    q = "Can Ada take the migration?"
    assert await c.commits(q, "Leave it with Ada then.") is True
    assert await c.commits(q, "Ada fixed login.") is False
    assert await c.commits(q, "Ada fixed login.") is False  # unreadable answer: fall back to the code check
    assert await CommitmentChecker(None).commits(q, "Yes, by Friday.") is True
    assert len(llm.calls) == 3


async def test_plain_status_questions_skip_the_slow_llm_check():
    llm = ScriptedLLM([{"commits": True}])
    c = CommitmentChecker(llm)
    assert await c.commits("What is Ada working on?", "Ada is on the API docs.") is False
    assert await c.commits("Is anything blocking her?", "Ada is waiting on keys.") is False
    assert llm.calls == []  # no second LLM request: about a second faster
    assert await c.commits("Anything blocking her?", "Yes, by Friday.") is True  # the code check still runs


def test_deferral_uses_owner(owner):
    assert deferral(owner) == "Good question. I'll pass that on to Ada Example and get back to you."


# ---- cost ---------------------------------------------------------------------

async def test_cost_tracking_and_cap():
    t = CostTracker(cap_usd=0.01, input_usd_per_mtok=1.0, output_usd_per_mtok=10.0)
    llm = MeteredLLM(ScriptedLLM(tokens=(5000, 500)), t)
    await llm.complete("s", "p")
    assert t.usd == pytest.approx(0.01) and t.capped and t.requests == 1
    assert t.summary()["input_tokens"] == 5000


# ---- record -------------------------------------------------------------------

def test_record_saved_as_json(owner, tmp_path):
    r = rec(owner)
    r.said.append(Said("Hello.", "introduction", latency_s=0.8))
    r.finish("meeting ended")
    path = r.save(tmp_path / "m")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert path.name.endswith("meet-google-com-abc-defg-hij.json")
    assert data["transcript"][0]["speaker"] == "Bob" and data["said"][0]["latency_s"] == 0.8
    assert data["end_reason"] == "meeting ended" and data["owner"] == "Ada Example"


# ---- Gemini over HTTP (a local fake server) ------------------------------------

async def test_gemini_request_and_usage(monkeypatch):
    seen = {}

    async def handler(request: web.Request):
        seen["key"] = request.headers.get("x-goog-api-key")
        seen["body"] = await request.json()
        if seen["body"]["contents"][0]["parts"][0]["text"] == "boom":
            return web.json_response({"error": {"message": "quota"}}, status=429)
        return web.json_response({"candidates": [{"content": {"parts": [{"text": '{"action":"silent"}'}]}}],
                                  "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 7, "thoughtsTokenCount": 3}})

    app = web.Application()
    app.router.add_post("/v1beta/models/{model}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(GeminiLLM, "ENDPOINT", f"http://127.0.0.1:{port}/v1beta/models/{{model}}")
    g = GeminiLLM("test-key", "gemini-test")
    try:
        r = await g.complete("sys", "hi")
        assert r == LLMResult('{"action":"silent"}', 120, 10)
        assert seen["key"] == "test-key"
        assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
        assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "sys"
        with pytest.raises(LLMError, match="429"):
            await g.complete("sys", "boom")
    finally:
        await g.close()
        await runner.cleanup()


# ---- settings -----------------------------------------------------------------

def test_brain_settings(tmp_path):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname="Ada"\n[brain]\nmodel="gemini-x"\ncost_cap_usd=0.2\nmax_chime_ins=1\n', encoding="utf-8")
    s = load_settings(cfg, env={"GEMINI_API_KEY": "gk-secret"}, env_file=tmp_path / "none")
    assert (s.gemini_model, s.meeting_cost_cap_usd, s.max_chime_ins) == ("gemini-x", 0.2, 1)
    assert "gk-secret" in s.secrets and "gk-secret" not in repr(s)
    d = load_settings(cfg, env={}, env_file=tmp_path / "none")
    assert d.meeting_cost_cap_usd == 0.2 and d.gemini_api_key == ""
    from saras.settings import ConfigError
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        d.require_gemini_key()


async def test_fallback_model_that_rejects_thinking_budget_is_asked_again_without_it():
    from saras.brain.llm import GeminiLLM, LLMError

    sent = []

    class G(GeminiLLM):
        async def _post(self, model, system, prompt, max_tokens, thinking_off):
            sent.append((model, thinking_off))
            if model == "main":
                raise LLMError("Gemini returned 503: busy", retryable=True)
            if thinking_off:
                raise LLMError("Gemini returned 400: Request contains an invalid argument.")
            return "ok"

    assert await G("k", "main", fallback_model="lite").complete("s", "p") == "ok"
    assert sent == [("main", True), ("lite", True), ("lite", False)]
