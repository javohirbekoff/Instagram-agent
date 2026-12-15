"""«Tarixni tozalash»: past commands and the activity feed are emptied; nothing else."""

from __future__ import annotations

import json

import pytest

from app.api import deps
from app.db.session import get_async_sessionmaker
from app.models import ActivityLog
from tests.integration.conftest import login

pytestmark = pytest.mark.db


async def test_clear_agent_history(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await login(client, google, "admin@example.com", "sub-admin")
    me = (await client.get("/api/v1/auth/me")).json()
    h = {"X-CSRF-Token": me["csrf_token"]}

    redis = client._transport.app.dependency_overrides[deps.redis_dep]()  # type: ignore[attr-defined]
    for jid, status in (("a1", "done"), ("a2", "running")):
        await redis.set(f"command:job:{jid}", json.dumps({"status": status, "command": jid}))
        await redis.lpush("command:history", jid)
    async with get_async_sessionmaker()() as db:
        db.add(ActivityLog(actor_type="system", action="published", level="info", message="x"))
        await db.commit()
    assert len((await client.get("/api/v1/agent/commands")).json()) == 2
    assert (await client.get("/api/v1/activity")).json()

    assert (await client.delete("/api/v1/agent/commands")).status_code == 403  # CSRF
    r = await client.delete("/api/v1/agent/commands", headers=h)
    assert r.status_code == 200 and r.json()["deleted"] == 1
    assert (await client.get("/api/v1/agent/commands")).json() == []
    assert await redis.get("command:job:a2")  # a running command still finishes

    r = await client.delete("/api/v1/activity", headers=h)
    assert r.status_code == 200 and r.json()["deleted"] >= 1
    assert (await client.get("/api/v1/activity")).json() == []
