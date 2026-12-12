from __future__ import annotations

import pytest

from tests.integration.conftest import login

pytestmark = pytest.mark.db


async def test_health_and_ready(app_client) -> None:  # type: ignore[no-untyped-def]
    client, _ = app_client
    assert (await client.get("/health")).json() == {"status": "ok"}
    ready = await client.get("/ready")
    assert ready.status_code == 200, ready.text
    assert ready.json()["checks"]["migrations"] == "ok"


async def test_admin_login_flow(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    resp = await login(client, google, "admin@example.com", "sub-admin")
    assert resp.status_code == 302
    assert resp.headers["location"] == "http://localhost:3000/calendar"
    set_cookie = resp.headers.get_list("set-cookie")
    assert any(c.startswith("xsm_session=") and "HttpOnly" in c for c in set_cookie)
    assert any("SameSite=lax" in c or "samesite=lax" in c.lower() for c in set_cookie)

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["role"] == "super_admin"
    csrf = body["csrf_token"]

    # logout requires CSRF
    assert (await client.post("/api/v1/auth/logout")).status_code == 403
    assert (await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})).status_code == 204
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_unknown_account_denied(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    resp = await login(client, google, "stranger@example.com", "sub-x")
    assert resp.status_code == 302
    assert "/?error=access_denied&reason=not_invited" in resp.headers["location"]
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_state_replay_rejected(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    start = await client.get("/api/v1/auth/google/login")
    state = start.headers["location"].split("state=")[1].split("&")[0]
    first = await client.get("/api/v1/auth/google/callback", params={"code": "c", "state": state})
    assert first.headers["location"] == "http://localhost:3000/"
    replay = await client.get("/api/v1/auth/google/callback", params={"code": "c", "state": state})
    assert "error=google_oauth_failed" in replay.headers["location"]


async def test_open_redirect_blocked(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    start = await client.get("/api/v1/auth/google/login", params={"next": "//evil.com"})
    state = start.headers["location"].split("state=")[1].split("&")[0]
    resp = await client.get("/api/v1/auth/google/callback", params={"code": "c", "state": state})
    assert resp.headers["location"] == "http://localhost:3000/"


async def test_invite_and_rbac(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await login(client, google, "admin@example.com", "sub-admin")
    csrf = (await client.get("/api/v1/auth/me")).json()["csrf_token"]
    h = {"X-CSRF-Token": csrf}

    # super_admin role can never be assigned
    bad = await client.post("/api/v1/admin/users", json={"email": "e@example.com", "role": "super_admin"}, headers=h)
    assert bad.status_code == 422
    ok = await client.post("/api/v1/admin/users", json={"email": "E@Example.com", "role": "viewer"}, headers=h)
    assert ok.status_code == 201 and ok.json()["email"] == "e@example.com"
    dup = await client.post("/api/v1/admin/users", json={"email": "e@example.com"}, headers=h)
    assert dup.status_code == 409

    users = (await client.get("/api/v1/admin/users")).json()["items"]
    admin_id = next(u["id"] for u in users if u["role"] == "super_admin")
    assert (await client.patch(f"/api/v1/admin/users/{admin_id}", json={"is_active": False}, headers=h)).status_code == 403

    # invited viewer can log in but cannot manage users
    await client.post("/api/v1/auth/logout", headers=h)
    resp = await login(client, google, "e@example.com", "sub-viewer")
    assert resp.headers["location"].endswith("/calendar")
    assert (await client.get("/api/v1/admin/users")).status_code == 403


async def test_admin_email_cannot_be_hijacked_by_other_google_sub(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await login(client, google, "admin@example.com", "sub-admin")
    client.cookies.clear()
    resp = await login(client, google, "admin@example.com", "different-sub")
    assert "error=access_denied" in resp.headers["location"]
