"""Switching the Google account used to sign in (several Super Admins)."""

from __future__ import annotations

import pytest

from tests.integration.conftest import login

pytestmark = pytest.mark.db


async def _csrf(client) -> dict[str, str]:  # type: ignore[no-untyped-def]
    return {"X-CSRF-Token": (await client.get("/api/v1/auth/me")).json()["csrf_token"]}


async def _logout(client) -> None:  # type: ignore[no-untyped-def]
    assert (await client.post("/api/v1/auth/logout", headers=await _csrf(client))).status_code == 204


async def test_add_account_on_site_then_sign_in_with_it(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    # Not allowed yet: clear message with the reason and the e-mail.
    denied = await login(client, google, "new@gmail.com", "sub-new")
    loc = denied.headers["location"]
    assert "error=access_denied" in loc and "reason=not_invited" in loc and "new%40gmail.com" in loc

    await login(client, google, "admin@example.com", "sub-admin")
    h = await _csrf(client)
    r = await client.put("/api/v1/settings/keys", headers=h,
                         json={"values": {"google_admin_emails": " New@Gmail.com ; other@gmail.com"}})
    assert r.status_code == 200, r.text
    field = next(f for f in r.json()["fields"] if f["key"] == "google_admin_emails")
    assert field["value"] == "new@gmail.com, other@gmail.com"
    assert r.json()["env_admin_emails"] == ["admin@example.com"]
    # Connect an Instagram-less workspace marker: the first admin's workspace must be shared.
    await _logout(client)

    ok = await login(client, google, "new@gmail.com", "sub-new")
    assert ok.headers["location"] == "http://localhost:3000/calendar"
    me = (await client.get("/api/v1/auth/me")).json()["user"]
    assert me["email"] == "new@gmail.com" and me["role"] == "super_admin"
    # The new admin sees the same (single) workspace data, e.g. the keys page works.
    assert (await client.get("/api/v1/settings/keys")).status_code == 200


async def test_cannot_remove_own_account(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await login(client, google, "admin@example.com", "sub-admin")
    h = await _csrf(client)
    await client.put("/api/v1/settings/keys", headers=h,
                     json={"values": {"google_admin_emails": "second@gmail.com"}})
    await _logout(client)
    await login(client, google, "second@gmail.com", "sub-2")
    h = await _csrf(client)
    # second@ is only allowed through the site list: removing it would lock them out.
    r = await client.put("/api/v1/settings/keys", headers=h,
                         json={"values": {"google_admin_emails": "third@gmail.com"}})
    assert r.status_code == 400 and "second@gmail.com" in r.json()["error"]["message"]
    r = await client.put("/api/v1/settings/keys", headers=h,
                         json={"values": {"google_admin_emails": "second@gmail.com, third@gmail.com"}})
    assert r.status_code == 200


async def test_invalid_email_list_rejected(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await login(client, google, "admin@example.com", "sub-admin")
    r = await client.put("/api/v1/settings/keys", headers=await _csrf(client),
                         json={"values": {"google_admin_emails": "not-an-email"}})
    assert r.status_code == 400


async def test_removed_admin_loses_access(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await login(client, google, "admin@example.com", "sub-admin")
    await client.put("/api/v1/settings/keys", headers=await _csrf(client),
                     json={"values": {"google_admin_emails": "old@gmail.com"}})
    await _logout(client)

    await login(client, google, "old@gmail.com", "sub-old")
    assert (await client.get("/api/v1/auth/me")).status_code == 200
    old_cookies = dict(client.cookies)

    # The env admin removes old@ from the list ...
    client.cookies.clear()
    await login(client, google, "admin@example.com", "sub-admin")
    r = await client.put("/api/v1/settings/keys", headers=await _csrf(client),
                         json={"values": {"google_admin_emails": None}})
    assert r.status_code == 200

    # ... old@'s open session ends at once, and it can no longer sign in.
    client.cookies.clear()
    client.cookies.update(old_cookies)
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    again = await login(client, google, "old@gmail.com", "sub-old")
    assert "reason=removed_from_admins" in again.headers["location"]


async def test_same_email_other_google_account_denied(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await login(client, google, "admin@example.com", "sub-admin")
    await _logout(client)
    resp = await login(client, google, "admin@example.com", "sub-someone-else")
    assert "reason=google_sub_mismatch" in resp.headers["location"]
