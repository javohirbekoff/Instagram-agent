"""Google OAuth 2.0 / OpenID Connect — Authorization Code flow with PKCE.

Docs: https://developers.google.com/identity/openid-connect/openid-connect
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from starlette.concurrency import run_in_threadpool

from app.core.errors import GoogleOAuthError

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"  # noqa: S105 - URL, not a secret
VALID_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


@dataclass(frozen=True, slots=True)
class GoogleIdentity:
    sub: str
    email: str
    email_verified: bool
    name: str | None
    picture: str | None


class GoogleOAuthClient:
    def __init__(self, *, client_id: str, client_secret: str, redirect_uri: str) -> None:
        self.client_id = client_id
        self._client_secret = client_secret
        self.redirect_uri = redirect_uri

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
            "access_type": "online",
        }
        return f"{AUTH_ENDPOINT}?{urlencode(params)}"

    async def exchange_code(self, *, code: str, code_verifier: str) -> dict[str, Any]:
        data = {
            "code": code,
            "client_id": self.client_id,
            "client_secret": self._client_secret,
            "redirect_uri": self.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(TOKEN_ENDPOINT, data=data)
        except httpx.HTTPError as exc:
            raise GoogleOAuthError("Google token endpoint unreachable") from exc
        if resp.status_code != 200:
            # Only Google's short error code (e.g. invalid_client, redirect_uri_mismatch,
            # invalid_grant) — never the full body.
            try:
                google_error = str(resp.json().get("error", ""))[:64]
            except ValueError:
                google_error = ""
            raise GoogleOAuthError(
                f"Google rejected the authorization code ({google_error or resp.status_code})",
                details={"status": resp.status_code, "google_error": google_error},
            )
        payload: dict[str, Any] = resp.json()
        if "id_token" not in payload:
            raise GoogleOAuthError("Google response missing id_token")
        return payload

    async def verify_id_token(self, token: str, *, expected_nonce: str) -> GoogleIdentity:
        try:
            claims: dict[str, Any] = await run_in_threadpool(
                google_id_token.verify_oauth2_token,
                token,
                google_requests.Request(),
                self.client_id,
                clock_skew_in_seconds=30,  # tolerate small PC clock drift
            )
        except ValueError as exc:
            raise GoogleOAuthError(f"Invalid Google id_token: {str(exc)[:150]}") from exc
        return identity_from_claims(claims, client_id=self.client_id, expected_nonce=expected_nonce)


def identity_from_claims(
    claims: dict[str, Any], *, client_id: str, expected_nonce: str
) -> GoogleIdentity:
    """Validate the security-relevant claims (separated for unit testing)."""
    if claims.get("iss") not in VALID_ISSUERS:
        raise GoogleOAuthError("Unexpected id_token issuer")
    if claims.get("aud") != client_id:
        raise GoogleOAuthError("id_token audience mismatch")
    if not expected_nonce or claims.get("nonce") != expected_nonce:
        raise GoogleOAuthError("id_token nonce mismatch")
    email = str(claims.get("email", "")).strip().lower()
    sub = str(claims.get("sub", ""))
    if not email or not sub:
        raise GoogleOAuthError("id_token missing email/sub")
    return GoogleIdentity(
        sub=sub,
        email=email,
        email_verified=bool(claims.get("email_verified")),
        name=claims.get("name"),
        picture=claims.get("picture"),
    )
