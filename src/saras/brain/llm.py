"""The `LLM` interface, the Gemini implementation and a scripted fake for tests."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

import aiohttp


class LLMError(Exception):
    pass


@dataclass(frozen=True)
class LLMResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(ABC):
    @abstractmethod
    async def complete(self, system: str, prompt: str, *, max_tokens: int = 500) -> LLMResult:
        """One request that must answer with a single JSON object (structured output)."""

    async def close(self) -> None:
        return None


class GeminiLLM(LLM):
    """Gemini over its REST API. Use a key from a billing-enabled project (paid tier)."""

    ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash", timeout: float = 20.0,
                 session: aiohttp.ClientSession | None = None):
        self._key, self.model, self._timeout = api_key, model, timeout
        self._session = session

    async def complete(self, system: str, prompt: str, *, max_tokens: int = 500) -> LLMResult:
        if self._session is None:
            self._session = aiohttp.ClientSession()
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
                "maxOutputTokens": max_tokens,
                "thinkingConfig": {"thinkingBudget": 0},  # replies must be fast
            },
        }
        try:
            async with self._session.post(
                self.ENDPOINT.format(model=self.model), json=body,
                headers={"x-goog-api-key": self._key},
                timeout=aiohttp.ClientTimeout(total=self._timeout),
            ) as r:
                data = await r.json(content_type=None)
                if r.status >= 400:
                    msg = (data.get("error") or {}).get("message", "") if isinstance(data, dict) else ""
                    raise LLMError(f"Gemini returned {r.status}: {msg[:200]}")
        except (aiohttp.ClientError, TimeoutError) as e:
            raise LLMError(f"Gemini request failed: {type(e).__name__}") from e
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("Gemini returned no answer") from e
        u = data.get("usageMetadata") or {}
        out = int(u.get("candidatesTokenCount", 0)) + int(u.get("thoughtsTokenCount", 0))
        return LLMResult(text, int(u.get("promptTokenCount", 0)), out)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


Responder = Callable[[str, str], "str | dict | LLMResult"]


class ScriptedLLM(LLM):
    """Fake LLM. `script` is a list of replies used in order, or a function (system, prompt) -> reply.
    A reply is a JSON string, a dict, or an LLMResult. Every call is kept in `.calls`."""

    def __init__(self, script: list | Responder | None = None, default: str | dict | None = None,
                 tokens: tuple[int, int] = (1000, 60)):
        self.script = script
        self.default = default if default is not None else {"action": "silent"}
        self.tokens = tokens
        self.calls: list[tuple[str, str]] = []

    async def complete(self, system: str, prompt: str, *, max_tokens: int = 500) -> LLMResult:
        self.calls.append((system, prompt))
        if callable(self.script):
            reply = self.script(system, prompt)
        elif self.script:
            reply = self.script.pop(0)
        else:
            reply = self.default
        if isinstance(reply, LLMResult):
            return reply
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(reply if isinstance(reply, str) else json.dumps(reply), *self.tokens)
