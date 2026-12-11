"""Dashboard, keys-from-website, Instagram connect + publish (Meta and S3 faked; no real calls)."""

from __future__ import annotations

import io

import pytest

from app.integrations.meta.graph import DiscoveredAccount, MetaGraph
from tests.integration.conftest import login

pytestmark = pytest.mark.db
PIL = pytest.importorskip("PIL")


async def _admin(client, google):  # type: ignore[no-untyped-def]
    await login(client, google, "admin@example.com", "sub-admin")
    me = (await client.get("/api/v1/auth/me")).json()
    return {"X-CSRF-Token": me["csrf_token"]}


def _jpeg() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (1080, 1080), (200, 100, 50)).save(buf, format="JPEG")
    return buf.getvalue()


async def test_dashboard_served_with_csp(app_client) -> None:  # type: ignore[no-untyped-def]
    client, _ = app_client
    r = await client.get("/")
    assert r.status_code == 200 and "Xasan AI" in r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert (await client.get("/static/app.js")).status_code == 200


async def test_keys_saved_encrypted_and_never_returned(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    secret = "AIzaSy-test-secret-123456"
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "gemini_api_key": secret, "gemini_model": "gemini-test", "meta_graph_api_version": "v26.0"}})
    assert r.status_code == 200, r.text
    assert secret not in r.text
    keys = (await client.get("/api/v1/settings/keys")).json()
    assert secret not in str(keys)
    row = next(f for f in keys["fields"] if f["key"] == "gemini_api_key")
    assert row["is_set"] and row["source"] == "site" and row["value"] is None

    integ = (await client.get("/api/v1/settings/integrations")).json()
    assert integ["active_llm"] == "gemini"

    bad = await client.put("/api/v1/settings/keys", headers=h, json={"values": {"meta_graph_api_version": "26"}})
    assert bad.status_code == 400
    # clearing falls back to env (empty) -> not connected
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {"gemini_api_key": None}})
    assert (await client.get("/api/v1/settings/integrations")).json()["active_llm"] is None


async def test_preview_without_ai_key_is_503(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    r = await client.post("/api/v1/content/preview", headers=h, json={"topic": "Python darslari"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "PROVIDER_NOT_CONNECTED"


async def test_connect_and_publish_with_duplicate_protection(app_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {"meta_graph_api_version": "v26.0"}})

    async def discover(self: MetaGraph) -> list[DiscoveredAccount]:
        if self.host != "facebook":
            raise AssertionError("should use facebook host first")
        return [DiscoveredAccount("17841", "xasan_test", "Xasan", None, "facebook")]

    calls: list[str] = []

    async def quota(self, ig):  # type: ignore[no-untyped-def]
        return (1, 100)

    async def container(self, ig, *, image_url, caption, alt_text=None, ai_generated=False):  # type: ignore[no-untyped-def]
        calls.append(image_url)
        return "C1"

    async def ready(self, cid, *, attempts=20, delay=3.0):  # type: ignore[no-untyped-def]
        return None

    async def publish(self, ig, cid):  # type: ignore[no-untyped-def]
        return "M1"

    async def permalink(self, mid):  # type: ignore[no-untyped-def]
        return "https://www.instagram.com/p/abc/"

    for name, fn in [("discover_accounts", discover), ("publishing_quota", quota),
                     ("create_image_container", container), ("wait_container_ready", ready),
                     ("publish_container", publish), ("permalink", permalink)]:
        monkeypatch.setattr(MetaGraph, name, fn)

    class FakeStorage:
        def __init__(self, settings):  # type: ignore[no-untyped-def]
            pass

        async def put(self, key, data, content_type):  # type: ignore[no-untyped-def]
            assert content_type == "image/jpeg" and data[:2] == b"\xff\xd8"
            return f"https://cdn.example.com/{key}"

    monkeypatch.setattr("app.services.instagram_service._storage", lambda settings, db: FakeStorage(settings))

    r = await client.post("/api/v1/instagram/accounts/token", headers=h, json={"access_token": "EAAB" + "x" * 40})
    assert r.status_code == 200, r.text
    acc_id = r.json()[0]["id"]
    accounts = (await client.get("/api/v1/instagram/accounts")).json()
    assert accounts[0]["username"] == "xasan_test"

    files = {"image": ("a.jpg", _jpeg(), "image/jpeg")}
    data = {"caption": "Salom dunyo #python", "ai_generated_media": "false"}
    r = await client.post(f"/api/v1/instagram/accounts/{acc_id}/publish", headers=h, files=files, data=data)
    assert r.status_code == 200, r.text
    assert r.json()["ig_media_id"] == "M1" and calls[0].startswith("https://cdn.example.com/instagram/")

    dup = await client.post(f"/api/v1/instagram/accounts/{acc_id}/publish", headers=h,
                            files={"image": ("a.jpg", _jpeg(), "image/jpeg")}, data=data)
    assert dup.status_code == 409

    posts = (await client.get("/api/v1/instagram/posts")).json()
    assert posts[0]["status"] == "published" and posts[0]["permalink"].startswith("https://www.instagram.com/")

    feed = (await client.get("/api/v1/activity")).json()
    actions = [f["action"] for f in feed]
    assert actions[0] == "published" and "instagram_connected" in actions
    assert feed[0]["permalink"].startswith("https://www.instagram.com/")

    not_img = await client.post(f"/api/v1/instagram/accounts/{acc_id}/publish", headers=h,
                                files={"image": ("x.jpg", b"not an image", "image/jpeg")},
                                data={"caption": "boshqa post"})
    assert not_img.status_code == 400


async def test_builtin_storage_serves_media_and_refuses_localhost(app_client, db) -> None:  # type: ignore[no-untyped-def]
    from app.core.config import Settings
    from app.core.errors import ProviderNotConnected
    from app.integrations.storage import DbStorage, get_storage

    client, _ = app_client
    local = Settings(app_base_url="http://localhost:8000")
    with pytest.raises(ProviderNotConnected):
        get_storage(local, db)

    public = Settings(app_base_url="https://agent.example.com")
    storage = get_storage(public, db)
    assert isinstance(storage, DbStorage)
    url = await storage.put("instagram/abc/2026/12/x.jpg", _jpeg(), "image/jpeg")
    await db.commit()
    assert url == "https://agent.example.com/media/instagram/abc/2026/12/x.jpg"

    r = await client.get("/media/instagram/abc/2026/12/x.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.content[:2] == b"\xff\xd8"
    assert (await client.get("/media/nope.jpg")).status_code == 404
