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


async def test_unified_login_button_connects_via_facebook(app_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    login = ("https://www.facebook.com/v26.0/dialog/oauth?client_id=999&config_id=55"
             "&response_type=code&redirect_uri=https%3A%2F%2Fold.example%2Fcb&state=x")
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "meta_app_id": "999000", "meta_app_secret": "meta-secret",
        "meta_graph_api_version": "v26.0", "meta_login_url": login}})
    assert r.status_code == 200, r.text
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    loc = urlsplit(r.headers["location"])
    q = parse_qs(loc.query)
    assert loc.netloc == "www.facebook.com" and q["config_id"] == ["55"]
    assert q["redirect_uri"][0].endswith("/api/v1/instagram/oauth/callback")
    assert q["state"] != ["x"]

    async def exchange(*, version, app_id, app_secret, redirect_uri, code):  # type: ignore[no-untyped-def]
        assert (version, app_id, app_secret, code) == ("v26.0", "999000", "meta-secret", "c1")
        return {"access_token": "EAA" + "s" * 40}

    async def discover(self):  # type: ignore[no-untyped-def]
        assert self.host == "facebook"
        return [DiscoveredAccount("1790", "brand.uz", "Brand", None, "facebook")]

    monkeypatch.setattr(ig_api, "exchange_unified_login_code", exchange)
    monkeypatch.setattr(MetaGraph, "discover_accounts", discover)
    r = await client.get("/api/v1/instagram/oauth/callback",
                         params={"code": "c1", "state": q["state"][0]}, follow_redirects=False)
    assert r.headers["location"] == "/?view=accounts&connected=1"
    accounts = (await client.get("/api/v1/instagram/accounts")).json()
    assert [(a["username"], a["login_type"]) for a in accounts] == [("brand.uz", "facebook_login")]


async def test_button_opens_meta_dialog_with_only_app_id_and_secret(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "meta_app_id": "999000"}})
    assert r.status_code == 200, r.text
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["error"] == ["meta_not_configured"] and "Meta App Secret" in q["msg"][0]
    assert "Meta App ID," not in q["msg"][0]

    # No Login URL and no Graph version saved: the dialog is still built from the App ID.
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "meta_app_secret": "meta-secret"}})
    assert r.status_code == 200, r.text
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    loc = urlsplit(r.headers["location"])
    q = parse_qs(loc.query)
    assert loc.netloc == "www.facebook.com" and loc.path.endswith("/dialog/oauth")
    assert q["client_id"] == ["999000"] and "instagram_manage_insights" in q["scope"][0]
    assert q["redirect_uri"][0].endswith("/api/v1/instagram/oauth/callback") and q["state"][0]

    # The app lacks a permission ("Invalid Scopes"): the admin can narrow the list.
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "meta_login_scopes": "instagram_basic, instagram_content_publish,pages_show_list"}})
    assert r.status_code == 200, r.text
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["scope"] == ["instagram_basic,instagram_content_publish,pages_show_list"]


async def test_meta_dialog_wins_when_both_apps_are_filled_in(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "instagram_app_id": "1234567890", "instagram_app_secret": "s3cret-value",
        "meta_app_id": "999000", "meta_app_secret": "meta-secret"}})
    assert r.status_code == 200, r.text
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    assert urlsplit(r.headers["location"]).netloc == "www.facebook.com"


async def test_business_login_url_opens_the_plain_facebook_dialog(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    login = ("https://business.facebook.com/dialog/oauth?client_id=999000&config_id=2355"
             "&display=popup&extras=%7B%7D&response_type=token&redirect_uri=https%3A%2F%2Fx.y%2Fcb")
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "meta_app_id": "999000", "meta_app_secret": "meta-secret", "meta_login_url": login}})
    assert r.status_code == 200, r.text
    r = await client.get("/api/v1/instagram/oauth/start", follow_redirects=False)
    loc = urlsplit(r.headers["location"])
    q = parse_qs(loc.query)
    assert loc.netloc == "www.facebook.com" and loc.path == "/v26.0/dialog/oauth"
    assert q["config_id"] == ["2355"] and q["response_type"] == ["code"]
    assert q["display"] == ["page"]
    assert q["redirect_uri"][0].endswith("/api/v1/instagram/oauth/callback") and q["state"][0]
