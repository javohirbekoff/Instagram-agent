"""Autopilot status and controls. Settings themselves are saved through /settings/keys."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter

from app.api.deps import Csrf, CurrentUser, DbDep, EffectiveSettingsDep, RedisDep, SuperAdmin
from app.core.errors import Conflict
from app.services import autopilot

log = logging.getLogger(__name__)
router = APIRouter(prefix="/autopilot", tags=["autopilot"])
_RUNNING: set[asyncio.Task[Any]] = set()


@router.get("/status")
async def get_status(_: CurrentUser, db: DbDep, settings: EffectiveSettingsDep) -> dict[str, Any]:
    return await autopilot.status(db, settings)


@router.post("/resume", status_code=204, dependencies=[Csrf])
async def resume(_: SuperAdmin, db: DbDep) -> None:
    await autopilot.resume(db)


@router.post("/run-now", status_code=202, dependencies=[Csrf])
async def run_now(_: SuperAdmin, redis: RedisDep) -> dict[str, Any]:
    """Create the next item right away (daily limits still apply). Runs in the background:
    AI writing + review takes 1–5 minutes; the result appears in the activity feed."""
    if await redis.exists("lock:autopilot:tick"):
        raise Conflict("Avtopilot hozir ishlayapti — bir necha daqiqadan keyin qayta urining")

    async def _job() -> None:
        try:
            await autopilot.run_cycle(force=True)
        except Exception:
            log.exception("autopilot run-now failed")

    task = asyncio.create_task(_job(), name="autopilot-run-now")
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)
    return {"started": True}
