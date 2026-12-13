"""Connecting an Instagram account with browser cookies (instagrapi faked)."""

from __future__ import annotations

import pytest

from app.integrations.instagram_session import SessionGraph
from app.integrations.meta.graph import DiscoveredAccount
from tests.integration.conftest import login

pytestmark = pytest.mark.db
SID = "1234567890%3AAbCdEfGhIjKlMn%3A12%3AAYfQ-some-long-session-value"


async def _admin(client, google):  # type: ignore[no-untyped-def]
    await login(client, google, "admin@example.com", "sub-admin")
    me = (await client.get("/api/v1/auth/me")).json()
    return {"X-CSRF-Token": me["csrf_token"]}


async def test_cookie_connect_requires_risk_ack_and_stores_session(app_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    seen = {}

    def fake_login(cookies, *, client_factory=None):  # type: ignore[no-untyped-def]
        seen["sid"] = cookies.sessionid
        return ({"v": 1, "settings": {"cookies": {"sessionid": cookies.sessionid}},
                 "user_id": "1234567890", "username": "xasan_shop"},
                DiscoveredAccount("1234567890", "xasan_shop", "Xasan", None, "session"))  # type: ignore[arg-type]

    monkeypatch.setattr("app.services.instagram_service.login_with_cookies", fake_login)
    body = {"cookies": f"csrftoken=c; sessionid={SID}"}
    r = await client.post("/api/v1/instagram/accounts/cookies", headers=h, json=body)
    assert r.status_code == 400 and "xavf" in r.text.lower()

    r = await client.post("/api/v1/instagram/accounts/cookies", headers=h,
                          json={**body, "accept_risk": True})
    assert r.status_code == 200, r.text
    acc = r.json()[0]
    assert acc["username"] == "xasan_shop" and acc["login_type"] == "session"
    assert seen["sid"].startswith("1234567890:")

    bad = await client.post("/api/v1/instagram/accounts/cookies", headers=h,
                            json={"cookies": "mid=abc; csrftoken=zzzzzzzzzzzzz",
                                  "accept_risk": True})
    assert bad.status_code == 400 and "sessionid" in bad.text

    # the stored, encrypted session builds the cookie adapter for every service
    import uuid

    from app.core.config import get_settings
    from app.db.session import get_async_sessionmaker
    from app.services.instagram_service import graph_for_account

    async with get_async_sessionmaker()() as db:
        _a, graph = await graph_for_account(db, get_settings(), uuid.UUID(acc["id"]))
    assert isinstance(graph, SessionGraph) and graph.host == "session"
    assert graph.current_state()["settings"]["cookies"]["sessionid"] == seen["sid"]
