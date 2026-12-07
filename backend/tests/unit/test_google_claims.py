import pytest

pytest.importorskip("httpx")
pytest.importorskip("google.oauth2")

from app.core.errors import GoogleOAuthError  # noqa: E402
from app.integrations.google_oauth import GoogleOAuthClient, identity_from_claims  # noqa: E402

CLIENT = "cid"
GOOD = {
    "iss": "https://accounts.google.com",
    "aud": CLIENT,
    "nonce": "n1",
    "sub": "123",
    "email": "Admin@Example.com",
    "email_verified": True,
}


def test_valid_claims() -> None:
    ident = identity_from_claims(GOOD, client_id=CLIENT, expected_nonce="n1")
    assert ident.email == "admin@example.com" and ident.email_verified


@pytest.mark.parametrize(
    "override",
    [{"iss": "evil"}, {"aud": "other"}, {"nonce": "x"}, {"email": ""}, {"sub": ""}],
)
def test_invalid_claims(override: dict[str, str]) -> None:
    with pytest.raises(GoogleOAuthError):
        identity_from_claims({**GOOD, **override}, client_id=CLIENT, expected_nonce="n1")


def test_authorization_url_contains_pkce_state_nonce() -> None:
    url = GoogleOAuthClient(client_id=CLIENT, client_secret="s", redirect_uri="http://x/cb").authorization_url(
        state="st", nonce="no", code_challenge="ch"
    )
    for part in ("state=st", "nonce=no", "code_challenge=ch", "code_challenge_method=S256", "scope=openid"):
        assert part in url
    assert "client_secret" not in url
