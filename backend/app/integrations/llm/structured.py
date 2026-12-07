"""Structured JSON generation with Pydantic validation, bounded repair attempts and backoff."""

from __future__ import annotations

import asyncio
import json
import random
import re
from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.integrations.llm.base import LLMInvalidOutput, LLMProvider, LLMResult, LLMRetryableError

T = TypeVar("T", bound=BaseModel)
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def extract_json(text: str) -> object:
    """Parse a JSON object from model text, tolerating ```json fences and leading prose."""
    cleaned = _FENCE.sub("", text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


@dataclass
class StructuredOutcome[M: BaseModel]:
    value: M
    calls: list[LLMResult] = field(default_factory=list)

    @property
    def input_tokens(self) -> int:
        return sum(c.input_tokens for c in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(c.output_tokens for c in self.calls)


async def _call_with_backoff(provider: LLMProvider, *, system: str, user: str, max_tokens: int,
                             max_retries: int, base_delay: float) -> LLMResult:
    attempt = 0
    while True:
        try:
            return await provider.complete_json(system=system, user=user, max_tokens=max_tokens)
        except LLMRetryableError as exc:
            if attempt >= max_retries:
                raise
            delay = exc.retry_after or base_delay * (2**attempt) + random.uniform(0, base_delay)  # noqa: S311
            await asyncio.sleep(min(delay, 60))
            attempt += 1


async def generate_structured(
    provider: LLMProvider,
    *,
    schema: type[T],
    system: str,
    user: str,
    max_tokens: int = 4000,
    max_repairs: int = 2,
    max_retries: int = 3,
    base_delay: float = 2.0,
) -> StructuredOutcome[T]:
    """Ask for JSON matching ``schema``; on invalid output, send the validation errors back
    (at most ``max_repairs`` times). Never returns unvalidated data."""
    schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    full_system = (
        f"{system}\n\nRespond with ONE JSON object only, no markdown, matching this JSON Schema:\n"
        f"{schema_json}"
    )
    calls: list[LLMResult] = []
    prompt = user
    last_error = ""
    for _ in range(max_repairs + 1):
        result = await _call_with_backoff(provider, system=full_system, user=prompt,
                                          max_tokens=max_tokens, max_retries=max_retries,
                                          base_delay=base_delay)
        calls.append(result)
        try:
            value = schema.model_validate(extract_json(result.text))
            return StructuredOutcome(value=value, calls=calls)
        except (json.JSONDecodeError, ValidationError) as exc:
            last_error = str(exc)[:2000]
            prompt = (
                f"{user}\n\nYour previous answer was invalid:\n{last_error}\n"
                "Return the corrected JSON object only."
            )
    raise LLMInvalidOutput("Model output failed validation after repairs",
                           details={"error": last_error[:500], "attempts": len(calls)})
