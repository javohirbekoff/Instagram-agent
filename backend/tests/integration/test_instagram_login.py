"""«Instagram orqali ulash»: log in on instagram.com, allow, done (no manual token)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from app.api.v1 import instagram as ig_api
from app.integrations.meta.graph import INSTAGRAM_SCOPES, DiscoveredAccount, MetaGraph
from tests.integration.test_dashboard_flow import _admin

pytestmark = pytest.mark.db


async def test_instagram_login_connects_the_account(app_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    assert r.headers["location"].startswith("/?view=keys&error=meta_not_configured")

    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "instagram_app_id": "1234567890", "instagram_app_secret": "s3cret-value"}})
    assert r.status_code == 200, r.text
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    loc = urlsplit(r.headers["location"])
    q = parse_qs(loc.query)
    assert (loc.netloc, loc.path) == ("www.instagram.com", "/oauth/authorize")
    assert q["client_id"] == ["1234567890"] and q["response_type"] == ["code"]
    assert q["scope"][0].split(",") == list(INSTAGRAM_SCOPES)
    assert q["redirect_uri"][0].endswith("/api/v1/instagram/oauth/callback")

    seen: dict[str, str] = {}

    async def exchange(*, app_id, app_secret, redirect_uri, code):  # type: ignore[no-untyped-def]
        seen.update(app_id=app_id, secret=app_secret, code=code)
        return {"access_token": "IGAA" + "t" * 40, "expires_in": 5184000}

    async def discover(self):  # type: ignore[no-untyped-def]
        assert self.host == "instagram"
        return [DiscoveredAccount("1789", "brand.uz", "Brand", None, "instagram")]

    monkeypatch.setattr(ig_api, "exchange_instagram_login_code", exchange)
    monkeypatch.setattr(MetaGraph, "discover_accounts", discover)
    r = await client.get("/api/v1/instagram/oauth/callback",
                         params={"code": "abc#_", "state": q["state"][0]}, follow_redirects=False)
    assert r.headers["location"] == "/?view=accounts&connected=1"
    assert seen == {"app_id": "1234567890", "secret": "s3cret-value", "code": "abc#_"}
    accounts = (await client.get("/api/v1/instagram/accounts")).json()
    assert [(a["username"], a["login_type"]) for a in accounts] == [("brand.uz", "instagram_login")]

    # the same state cannot be used twice
    r = await client.get("/api/v1/instagram/oauth/callback",
                         params={"code": "abc", "state": q["state"][0]}, follow_redirects=False)
    assert "state_expired" in r.headers["location"]
