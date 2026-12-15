"""Auto-replies to comments and Direct messages: status, history and a manual run.
Settings themselves are saved through /settings/keys (replies_* keys)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import Csrf, CurrentUser, DbDep, EffectiveSettingsDep, RedisDep, SuperAdmin
from app.core.errors import Conflict
from app.services import replies

log = logging.getLogger(__name__)
router = APIRouter(prefix="/replies", tags=["replies"])
_RUNNING: set[asyncio.Task[Any]] = set()


@router.get("/summary")
async def get_summary(_: CurrentUser, db: DbDep, settings: EffectiveSettingsDep,
                      redis: RedisDep) -> dict[str, Any]:
    return await replies.summary(db, settings, redis)


@router.get("")
async def list_replies(_: CurrentUser, db: DbDep, kind: str | None = Query(None),
                       status: str | None = Query(None),
                       limit: int = Query(50, ge=1, le=200)) -> list[dict[str, Any]]:
    return await replies.recent(db, kind=kind, status=status, limit=limit)


@router.post("/run-now", status_code=202, dependencies=[Csrf])
async def run_now(_: SuperAdmin, redis: RedisDep) -> dict[str, Any]:
    """Check new comments and DMs right away (runs in the background, ~10–60 s)."""
    if await redis.exists("lock:replies:tick"):
        raise Conflict("Agent hozir javob yozmoqda — birozdan keyin qayta urining")
    await replies.forget_permission_problems(redis)

    async def _job() -> None:
        try:
            await replies.run_replies()
        except Exception:
            log.exception("manual auto-replies run failed")

    task = asyncio.create_task(_job(), name="replies-run-now")
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)
    return {"status": "started"}
