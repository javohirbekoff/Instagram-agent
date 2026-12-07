import pytest

pytest.importorskip("pydantic_settings")

from app.core.config import Settings, normalize_database_url  # noqa: E402


@pytest.mark.parametrize(
    "url",
    ["postgres://u:p@h:5432/d", "postgresql://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"],
)
def test_database_url_normalized(url: str) -> None:
    assert normalize_database_url(url) == "postgresql+psycopg://u:p@h:5432/d"


def test_admin_email_lowercased() -> None:
    assert Settings(google_admin_email="  Admin@Example.COM ").google_admin_email == "admin@example.com"


def test_production_requires_secrets() -> None:
    with pytest.raises(ValueError, match="SESSION_SECRET"):
        Settings(app_env="production", session_secret="short", token_encryption_keys="")


def test_production_ok() -> None:
    s = Settings(
        app_env="production",
        session_secret="s" * 40,
        token_encryption_keys="k",
        google_client_id="id",
        google_client_secret="secret",
        google_admin_email="a@b.co",
        google_redirect_uri="https://app.example.com/api/v1/auth/google/callback",
        app_base_url="https://app.example.com",
    )
    assert s.is_production and s.cookie_secure
