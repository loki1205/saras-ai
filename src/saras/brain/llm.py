"""The `LLM` interface, the Gemini implementation and a scripted fake for tests."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

import aiohttp


class LLMError(Exception):
    def __init__(self, message: str = "", retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable  # busy, overloaded or timed out: another model may answer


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
                 session: aiohttp.ClientSession | None = None, fallback_model: str = ""):
        self._key, self.model, self._timeout = api_key, model, timeout
        self.fallback_model = fallback_model if fallback_model != model else ""
        self._session = session

    async def complete(self, system: str, prompt: str, *, max_tokens: int = 500) -> LLMResult:
        """Busy or down (429, 5xx, timeout)? Try the fallback model at once rather than staying silent."""
        try:
            return await self._complete(self.model, system, prompt, max_tokens)
        except LLMError as e:
            if not self.fallback_model or not e.retryable:
                raise
            from ..logs import log
            log.warning("%s; trying %s", e, self.fallback_model)
            return await self._complete(self.fallback_model, system, prompt, max_tokens)

    async def _complete(self, model: str, system: str, prompt: str, max_tokens: int) -> LLMResult:
        try:
            return await self._post(model, system, prompt, max_tokens, thinking_off=True)
        except LLMError as e:
            # Some newer models reject a thinking budget of 0: ask again with their default setting.
            if "400" in str(e) and "think" in str(e).lower():
                return await self._post(model, system, prompt, max_tokens, thinking_off=False)
            raise

    async def _post(self, model: str, system: str, prompt: str, max_tokens: int, thinking_off: bool) -> LLMResult:
        if self._session is None:
            self._session = aiohttp.ClientSession()
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
                "maxOutputTokens": max_tokens,
            },
        }
        if thinking_off:
            body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}  # replies must be fast
        try:
            async with self._session.post(
                self.ENDPOINT.format(model=model), json=body,
                headers={"x-goog-api-key": self._key},
                timeout=aiohttp.ClientTimeout(total=self._timeout),
            ) as r:
                data = await r.json(content_type=None)
                if r.status >= 400:
                    msg = (data.get("error") or {}).get("message", "") if isinstance(data, dict) else ""
                    raise LLMError(f"Gemini returned {r.status}: {msg[:200]}", retryable=r.status == 429 or r.status >= 500)
        except (aiohttp.ClientError, TimeoutError) as e:
            raise LLMError(f"Gemini request failed: {type(e).__name__}", retryable=True) from e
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
