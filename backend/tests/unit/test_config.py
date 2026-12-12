import pytest

pytest.importorskip("pydantic_settings")

from app.core.config import Settings, normalize_database_url, parse_email_list  # noqa: E402


@pytest.mark.parametrize(
    "url",
    ["postgres://u:p@h:5432/d", "postgresql://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"],
)
def test_database_url_normalized(url: str) -> None:
    assert normalize_database_url(url) == "postgresql+psycopg://u:p@h:5432/d"


def test_admin_email_lowercased() -> None:
    assert Settings(google_admin_email="  Admin@Example.COM ").google_admin_email == "admin@example.com"


def test_production_requires_secrets() -> None:
    with pytest.raises(ValueError, match="TOKEN_ENCRYPTION_KEYS"):
        Settings(app_env="production", token_encryption_keys="")


def test_urls_derived_from_base() -> None:
    s = Settings(app_base_url="https://x.up.railway.app/", frontend_origin="", google_redirect_uri="",
                 meta_redirect_uri="")
    assert s.frontend_origin == "https://x.up.railway.app"
    assert s.google_redirect_uri == "https://x.up.railway.app/api/v1/auth/google/callback"
    assert s.meta_redirect_uri == "https://x.up.railway.app/api/v1/instagram/oauth/callback"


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


def test_builtin_storage_needs_public_https() -> None:
    from app.core.config import Settings
    from app.integrations.storage import builtin_storage_usable

    assert not builtin_storage_usable(Settings(app_base_url="http://localhost:8000"))
    assert not builtin_storage_usable(Settings(app_base_url="https://localhost:8000"))
    assert not builtin_storage_usable(Settings(app_base_url="http://agent.example.com"))
    assert builtin_storage_usable(Settings(app_base_url="https://xasan.up.railway.app"))


def test_admin_email_list() -> None:
    s = Settings(google_admin_email="A@x.com, b@Y.com;a@x.com", google_admin_emails="c@z.com")
    assert s.google_admin_email == "a@x.com,b@y.com"
    assert s.admin_emails == {"a@x.com", "b@y.com", "c@z.com"}


def test_admin_email_list_rejects_typos() -> None:
    with pytest.raises(ValueError):
        Settings(google_admin_email="a@x.com, oops")
    assert parse_email_list("") == []
    assert parse_email_list(" a@b.co \n c@d.uz ") == ["a@b.co", "c@d.uz"]
