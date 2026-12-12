"""Pick the configured LLM provider. No key -> ProviderNotConnected (never a fake answer)."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.core.errors import ProviderNotConnected
from app.integrations.llm.base import LLMProvider

PROVIDER_ORDER = ("claude_code", "anthropic", "openai", "gemini")
API_PROVIDERS = ("anthropic", "openai", "gemini")


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    name: str
    connected: bool
    model: str
    reason: str | None = None


def provider_statuses(settings: Settings) -> list[ProviderStatus]:
    out: list[ProviderStatus] = []
    out.append(_claude_code_status(settings))
    for name in API_PROVIDERS:
        key = getattr(settings, f"{name}_api_key").get_secret_value()
        model = getattr(settings, f"{name}_model")
        reason = None
        if not key:
            reason = f"{name.upper()}_API_KEY is empty"
        elif not model:
            reason = f"{name.upper()}_MODEL is empty"
        out.append(ProviderStatus(name=name, connected=reason is None, model=model, reason=reason))
    return out


def _claude_code_status(settings: Settings) -> ProviderStatus:
    from app.integrations.llm.claude_code import find_claude, usable_model

    reason = None
    if settings.claude_code_enabled != "on":
        reason = "Claude obunasi yoqilmagan"
    elif find_claude(settings.claude_code_path) is None:
        reason = "Claude Code topilmadi (o'rnating yoki CLAUDE_CODE_PATH ni to'g'rilang)"
    return ProviderStatus(name="claude_code", connected=reason is None,
                          model=usable_model(settings.claude_code_model) or "obuna modeli", reason=reason)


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
                "AI ulanmagan: Claude obunasini yoqing yoki Claude/ChatGPT/Gemini API kalitini kiriting."
            )
        name = ready[0]

    if name == "claude_code":
        from app.integrations.llm.claude_code import ClaudeCodeProvider, find_claude

        return ClaudeCodeProvider(
            find_claude(settings.claude_code_path) or settings.claude_code_path,
            settings.claude_code_model, settings.claude_code_timeout_seconds,
            settings.claude_code_oauth_token.get_secret_value() or None)

    from app.integrations.llm import http_providers as hp  # httpx imported only when needed

    cls = {"anthropic": hp.AnthropicProvider, "openai": hp.OpenAIProvider,
           "gemini": hp.GeminiProvider}[name]
    return cls(
        getattr(settings, f"{name}_api_key").get_secret_value(),
        getattr(settings, f"{name}_model"),
        settings.ai_timeout_seconds,
    )
