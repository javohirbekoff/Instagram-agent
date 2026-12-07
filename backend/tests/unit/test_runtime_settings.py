import pytest

pytest.importorskip("pydantic_settings")
pytest.importorskip("sqlalchemy")

from app.core.config import Settings  # noqa: E402
from app.core.errors import ValidationFailed  # noqa: E402
from app.integrations.llm.registry import get_llm, provider_statuses  # noqa: E402
from app.services.runtime_settings import (  # noqa: E402
    FIELDS_BY_KEY,
    apply_overrides,
    describe,
    validate_value,
)


def test_validation() -> None:
    assert validate_value(FIELDS_BY_KEY["meta_graph_api_version"], " v26.0 ") == "v26.0"
    for key, bad in [("meta_graph_api_version", "26"), ("llm_provider", "grok"),
                     ("meta_app_id", "abc"), ("s3_public_base_url", "http://insecure")]:
        with pytest.raises(ValidationFailed):
            validate_value(FIELDS_BY_KEY[key], bad)


def test_overrides_apply_and_secrets_never_described() -> None:
    base = Settings()
    eff = apply_overrides(base, {"gemini_api_key": "AIza-secret-value", "gemini_model": "gemini-x"})
    assert eff.gemini_api_key.get_secret_value() == "AIza-secret-value"
    assert any(s.name == "gemini" and s.connected for s in provider_statuses(eff))
    desc = describe(base, {"gemini_api_key": "AIza-secret-value", "gemini_model": "gemini-x"})
    flat = repr(desc)
    assert "AIza-secret-value" not in flat
    row = next(d for d in desc if d["key"] == "gemini_api_key")
    assert row["is_set"] and row["source"] == "site" and row["value"] is None


def test_no_provider_is_not_connected() -> None:
    from app.core.errors import ProviderNotConnected

    with pytest.raises(ProviderNotConnected):
        get_llm(Settings(anthropic_api_key="", openai_api_key="", gemini_api_key=""))
