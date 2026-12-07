"""HTTP adapters for Anthropic, OpenAI and Gemini (plain REST via httpx, no vendor SDKs).

Docs:
- Anthropic Messages API: https://docs.claude.com/en/api/messages
- OpenAI Chat Completions: https://platform.openai.com/docs/api-reference/chat
- Gemini generateContent: https://ai.google.dev/api/generate-content
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.integrations.llm.base import LLMError, LLMResult, LLMRetryableError

_RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


def _raise_for_status(resp: httpx.Response, provider: str) -> None:
    if resp.status_code < 400:
        return
    retry_after: float | None = None
    try:
        retry_after = float(resp.headers.get("retry-after", ""))
    except ValueError:
        retry_after = None
    # Never include the response body: it can echo prompts. Status is enough for ops.
    message = f"{provider} API returned HTTP {resp.status_code}"
    if resp.status_code in _RETRYABLE_STATUS:
        raise LLMRetryableError(message, retry_after=retry_after)
    if resp.status_code in (401, 403):
        raise LLMError(f"{provider} API key rejected (HTTP {resp.status_code})")
    raise LLMError(message, details={"status": resp.status_code})


async def _post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float,
                provider: str) -> tuple[dict[str, Any], int, httpx.Response]:
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers=headers, json=json)
    except httpx.TimeoutException as exc:
        raise LLMRetryableError(f"{provider} API timeout") from exc
    except httpx.HTTPError as exc:
        raise LLMRetryableError(f"{provider} API unreachable") from exc
    _raise_for_status(resp, provider)
    latency = int((time.monotonic() - started) * 1000)
    return resp.json(), latency, resp


class AnthropicProvider:
    name = "anthropic"
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str, timeout: float) -> None:
        self._key, self.model, self._timeout = api_key, model, timeout

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {"x-api-key": self._key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        data, latency, resp = await _post(self.URL, headers=headers, json=body,
                                          timeout=self._timeout, provider=self.name)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage", {})
        return LLMResult(text=text, provider=self.name, model=data.get("model", self.model),
                         input_tokens=int(usage.get("input_tokens", 0)),
                         output_tokens=int(usage.get("output_tokens", 0)),
                         request_id=resp.headers.get("request-id") or data.get("id"),
                         latency_ms=latency)


class OpenAIProvider:
    name = "openai"
    URL = "https://api.openai.com/v1/chat/completions"

    def __init__(self, api_key: str, model: str, timeout: float) -> None:
        self._key, self.model, self._timeout = api_key, model, timeout

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"},
            "max_completion_tokens": max_tokens,
        }
        headers = {"authorization": f"Bearer {self._key}", "content-type": "application/json"}
        data, latency, resp = await _post(self.URL, headers=headers, json=body,
                                          timeout=self._timeout, provider=self.name)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("openai API returned no choices")
        usage = data.get("usage", {})
        return LLMResult(text=choices[0].get("message", {}).get("content") or "",
                         provider=self.name, model=data.get("model", self.model),
                         input_tokens=int(usage.get("prompt_tokens", 0)),
                         output_tokens=int(usage.get("completion_tokens", 0)),
                         request_id=resp.headers.get("x-request-id") or data.get("id"),
                         latency_ms=latency)


class GeminiProvider:
    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, model: str, timeout: float) -> None:
        self._key, self.model, self._timeout = api_key, model, timeout

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json",
                                 "maxOutputTokens": max_tokens},
        }
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}
        data, latency, _ = await _post(self.URL.format(model=self.model), headers=headers,
                                       json=body, timeout=self._timeout, provider=self.name)
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError("gemini API returned no candidates (possibly blocked by safety filters)")
        parts = candidates[0].get("content", {}).get("parts", [])
        usage = data.get("usageMetadata", {})
        return LLMResult(text="".join(p.get("text", "") for p in parts), provider=self.name,
                         model=self.model,
                         input_tokens=int(usage.get("promptTokenCount", 0)),
                         output_tokens=int(usage.get("candidatesTokenCount", 0)),
                         request_id=data.get("responseId"), latency_ms=latency)
