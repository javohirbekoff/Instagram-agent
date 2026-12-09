"""Scheduled publishing + token refresh (Meta and S3 faked; no real calls)."""

from __future__ import annotations

from datetime import timedelta

import fakeredis
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.timeutil import now_utc
from app.integrations.meta.graph import DiscoveredAccount, MetaError, MetaGraph
from app.models import OAuthCredential, ScheduledPost
from tests.integration.test_dashboard_flow import _admin, _jpeg

pytestmark = pytest.mark.db


class FakeStorage:
    def __init__(self, settings):  # type: ignore[no-untyped-def]
        pass

    def public_url(self, key: str) -> str:
        return f"https://cdn.example.com/{key}"

    async def put(self, key, data, content_type):  # type: ignore[no-untyped-def]
        return self.public_url(key)


def _fake_meta(monkeypatch, *, host: str = "facebook", publish_error: Exception | None = None):  # type: ignore[no-untyped-def]
    published: list[str] = []

    async def discover(self):  # type: ignore[no-untyped-def]
        if self.host != host:
            raise MetaError("wrong host")
        return [DiscoveredAccount("17841", "xasan_test", "Xasan", None, host)]  # type: ignore[arg-type]

    async def quota(self, ig):  # type: ignore[no-untyped-def]
        return (0, 100)

    async def container(self, ig, *, image_url, caption, alt_text=None, ai_generated=False):  # type: ignore[no-untyped-def]
        return "C1"

    async def ready(self, cid, *, attempts=20, delay=3.0):  # type: ignore[no-untyped-def]
        return None

    async def publish(self, ig, cid):  # type: ignore[no-untyped-def]
        if publish_error is not None:
            raise publish_error
        published.append(cid)
        return "M1"

    async def permalink(self, mid):  # type: ignore[no-untyped-def]
        return "https://www.instagram.com/p/abc/"

    async def status(self, cid):  # type: ignore[no-untyped-def]
        return "FINISHED"

    for name, fn in [("discover_accounts", discover), ("publishing_quota", quota),
                     ("create_image_container", container), ("wait_container_ready", ready),
                     ("publish_container", publish), ("permalink", permalink),
                     ("container_status", status)]:
        monkeypatch.setattr(MetaGraph, name, fn)
    monkeypatch.setattr("app.services.instagram_service._storage", lambda settings, db: FakeStorage(settings))
    return published


async def _setup(client, google, monkeypatch, **kw):  # type: ignore[no-untyped-def]
    h = await _admin(client, google)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {"meta_graph_api_version": "v26.0"}})
    published = _fake_meta(monkeypatch, **kw)
    r = await client.post("/api/v1/instagram/accounts/token", headers=h, json={"access_token": "EAAB" + "x" * 40})
    assert r.status_code == 200, r.text
    return h, r.json()[0]["id"], published


async def _schedule(client, h, acc_id, when: str):  # type: ignore[no-untyped-def]
    return await client.post(f"/api/v1/instagram/accounts/{acc_id}/schedule", headers=h,
                             files={"image": ("a.jpg", _jpeg(), "image/jpeg")},
                             data={"caption": "Rejadagi post #python", "scheduled_at": when})


async def _tick(db_url: str):  # type: ignore[no-untyped-def]
    from app.core.config import get_settings
    from app.services.scheduler import run_once

    engine = create_async_engine(db_url, poolclass=NullPool)
    try:
        return await run_once(get_settings(), maker=async_sessionmaker(engine, expire_on_commit=False),
                              redis=fakeredis.FakeAsyncRedis())
    finally:
        await engine.dispose()


async def _make_due(db_url: str) -> None:
    engine = create_async_engine(db_url, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(update(ScheduledPost).where(ScheduledPost.status == "scheduled")
                           .values(scheduled_at=now_utc() - timedelta(seconds=5)))
    await engine.dispose()


async def test_schedule_validation_and_cancel(app_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, acc, _ = await _setup(client, google, monkeypatch)
    past = await _schedule(client, h, acc, "2020-01-01T10:00")
    assert past.status_code == 400
    later = (now_utc() + timedelta(days=1)).isoformat()
    r = await _schedule(client, h, acc, later)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    lst = (await client.get("/api/v1/instagram/scheduled")).json()
    assert lst["items"][0]["status"] == "scheduled"
    assert (await client.post(f"/api/v1/instagram/scheduled/{sid}/cancel", headers=h)).status_code == 204
    assert (await client.get("/api/v1/instagram/scheduled")).json()["items"] == []
    again = await client.post(f"/api/v1/instagram/scheduled/{sid}/cancel", headers=h)
    assert again.status_code == 409


async def test_due_post_is_published_once(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, acc, published = await _setup(client, google, monkeypatch)
    r = await _schedule(client, h, acc, (now_utc() + timedelta(hours=1)).isoformat())
    assert r.status_code == 201, r.text

    stats = await _tick(migrated_db)  # not due yet
    assert stats["published_attempts"] == 0 and published == []

    await _make_due(migrated_db)
    await _tick(migrated_db)
    await _tick(migrated_db)  # second tick must not publish again
    assert published == ["C1"]
    posts = (await client.get("/api/v1/instagram/posts")).json()
    assert posts[0]["status"] == "published"


async def test_retryable_error_is_retried_later(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, acc, _ = await _setup(client, google, monkeypatch,
                             publish_error=MetaError("busy", retryable=True))
    await _schedule(client, h, acc, (now_utc() + timedelta(hours=1)).isoformat())
    await _make_due(migrated_db)
    await _tick(migrated_db)
    item = (await client.get("/api/v1/instagram/scheduled")).json()["items"][0]
    assert item["status"] == "scheduled" and item["attempts"] == 1 and item["next_attempt_at"]
    assert "busy" in item["error"]


async def test_interrupted_publish_needs_manual_check(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, acc, published = await _setup(client, google, monkeypatch)
    await _schedule(client, h, acc, (now_utc() + timedelta(hours=1)).isoformat())
    engine = create_async_engine(migrated_db, poolclass=NullPool)
    async with engine.begin() as conn:  # simulate a crash in the middle of publishing
        await conn.execute(update(ScheduledPost).values(
            status="publishing", locked_until=now_utc() - timedelta(minutes=1)))
    await engine.dispose()
    await _tick(migrated_db)
    item = (await client.get("/api/v1/instagram/scheduled")).json()["items"][0]
    assert item["status"] == "manual_action_required" and published == []


async def test_instagram_token_refresh(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await _setup(client, google, monkeypatch, host="instagram")
    engine = create_async_engine(migrated_db, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(update(OAuthCredential).values(
            last_refreshed_at=now_utc() - timedelta(days=8)))
    await engine.dispose()

    async def fake_refresh(token, *, transport=None):  # type: ignore[no-untyped-def]
        assert token.startswith("EAAB")
        return {"access_token": "IGAA" + "n" * 40, "token_type": "bearer", "expires_in": 5184000}

    monkeypatch.setattr("app.services.instagram_service.refresh_instagram_token", fake_refresh)
    stats = await _tick(migrated_db)
    assert stats["tokens_refreshed"] == 1
    stats = await _tick(migrated_db)  # fresh token: nothing to do
    assert stats["tokens_refreshed"] == 0
