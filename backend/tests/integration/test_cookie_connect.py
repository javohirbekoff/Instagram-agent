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


async def test_dead_cookie_session_pauses_account_until_reconnect(app_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import uuid

    from app.core.config import get_settings
    from app.db.session import get_async_sessionmaker
    from app.integrations.meta.graph import MetaTokenInvalid
    from app.models import ActivityLog, InstagramAccount
    from app.services.instagram_service import graph_for_account
    from sqlalchemy import select

    client, google = app_client
    h = await _admin(client, google)

    def fake_login(cookies, *, client_factory=None):  # type: ignore[no-untyped-def]
        return ({"v": 1, "settings": {}, "user_id": "1234567890", "username": "xasan_shop"},
                DiscoveredAccount("1234567890", "xasan_shop", "Xasan", None, "session"))  # type: ignore[arg-type]

    monkeypatch.setattr("app.services.instagram_service.login_with_cookies", fake_login)
    r = await client.post("/api/v1/instagram/accounts/cookies", headers=h,
                          json={"cookies": f"sessionid={SID}", "accept_risk": True})
    acc_id = uuid.UUID(r.json()[0]["id"])

    calls = []

    class Dead:
        def set_settings(self, s):  # type: ignore[no-untyped-def]
            return True

        def user_info_v1(self, pk):  # type: ignore[no-untyped-def]
            calls.append(pk)
            raise type("ClientUnauthorizedError", (Exception,), {})(
                "401 Client Error: Unauthorized for url: https://www.instagram.com/graphql/query/")

    monkeypatch.setattr("app.integrations.instagram_session._default_client", Dead)
    async with get_async_sessionmaker()() as db:
        _a, graph = await graph_for_account(db, get_settings(), acc_id)
        with pytest.raises(MetaTokenInvalid):
            await graph.account_info("1234567890")
        with pytest.raises(MetaTokenInvalid):  # no second request with a dead session
            await graph.account_info("1234567890")
    assert len(calls) == 1

    async with get_async_sessionmaker()() as db:
        acc = await db.get(InstagramAccount, acc_id)
        assert acc.status == "reauth_required"
        logs = (await db.execute(select(ActivityLog).where(
            ActivityLog.action == "session_expired"))).scalars().all()
        assert len(logs) == 1 and "cookies eskirdi" in logs[0].message
        with pytest.raises(MetaTokenInvalid, match="cookies eskirdi"):
            await graph_for_account(db, get_settings(), acc_id)
    assert len(calls) == 1  # paused: Instagram is not asked again

    info = await client.get(f"/api/v1/instagram/accounts/{acc_id}/info")
    assert info.status_code == 401 and "cookies eskirdi" in info.text
    st = (await client.get("/api/v1/autopilot/status")).json()
    assert st["mode"] == "reauth"

    # reconnecting with fresh cookies brings the account back
    r = await client.post("/api/v1/instagram/accounts/cookies", headers=h,
                          json={"cookies": f"sessionid={SID}", "accept_risk": True})
    assert r.json()[0]["status"] == "connected"
