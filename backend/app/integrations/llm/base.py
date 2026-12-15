"""Common types for LLM providers. Standard library only (testable without HTTP deps)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core.errors import AppError


@dataclass(frozen=True, slots=True)
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    request_id: str | None = None
    latency_ms: int | None = None


class LLMProvider(Protocol):
    name: str
    model: str

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        """Return the model's raw text, asked to be a single JSON object."""
        ...


class LLMError(AppError):
    code, status_code, retryable = "LLM_ERROR", 502, False


class LLMLimitError(LLMError):
    """The Claude subscription's usage limit is used up. Retrying before ``resets_at`` only
    wastes time, so callers pause until then."""

    code = "LLM_LIMIT"

    def __init__(self, message: str = "", *, resets_at: datetime | None = None) -> None:
        super().__init__(message)
        self.resets_at = resets_at


class LLMRetryableError(LLMError):
    """Timeouts, 429 rate limits, 5xx/overloaded — safe to retry with backoff."""

    code, retryable = "LLM_TEMPORARY_ERROR", True

    def __init__(self, message: str = "", *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LLMInvalidOutput(LLMError):
    code = "LLM_INVALID_OUTPUT"
