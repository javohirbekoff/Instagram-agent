"""Pick the configured LLM provider. No key -> ProviderNotConnected (never a fake answer)."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.core.errors import ProviderNotConnected
from app.integrations.llm.base import LLMProvider

PROVIDER_ORDER = ("anthropic", "openai", "gemini")


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    name: str
    connected: bool
    model: str
    reason: str | None = None


def provider_statuses(settings: Settings) -> list[ProviderStatus]:
    out: list[ProviderStatus] = []
    for name in PROVIDER_ORDER:
        key = getattr(settings, f"{name}_api_key").get_secret_value()
        model = getattr(settings, f"{name}_model")
        reason = None
        if not key:
            reason = f"{name.upper()}_API_KEY is empty"
        elif not model:
            reason = f"{name.upper()}_MODEL is empty"
        out.append(ProviderStatus(name=name, connected=reason is None, model=model, reason=reason))
    return out


def get_llm(settings: Settings) -> LLMProvider:
    statuses = {s.name: s for s in provider_statuses(settings)}
    if settings.llm_provider != "auto":
        chosen = statuses[settings.llm_provider]
        if not chosen.connected:
            raise ProviderNotConnected(f"LLM provider '{chosen.name}' not connected: {chosen.reason}")
        name = chosen.name
    else:
        ready = [n for n in PROVIDER_ORDER if statuses[n].connected]
        if not ready:
            raise ProviderNotConnected(
                "No AI provider connected. Set one of ANTHROPIC_/OPENAI_/GEMINI_ API_KEY + MODEL."
            )
        name = ready[0]

    from app.integrations.llm import http_providers as hp  # httpx imported only when needed

    cls = {"anthropic": hp.AnthropicProvider, "openai": hp.OpenAIProvider,
           "gemini": hp.GeminiProvider}[name]
    return cls(
        getattr(settings, f"{name}_api_key").get_secret_value(),
        getattr(settings, f"{name}_model"),
        settings.ai_timeout_seconds,
    )
