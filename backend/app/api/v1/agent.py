"""Commands to the agent ("30 kunlik reja", "bugun 12:00 da Reels") and dashboard analytics."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.deps import (
    Csrf,
    CurrentUser,
    DbDep,
    EffectiveSettingsDep,
    RedisDep,
    rate_limit,
    require_roles,
)
from app.core.errors import NotFound
from app.integrations.llm.registry import get_llm
from app.models import User
from app.services import analytics, commands

router = APIRouter(tags=["agent"])
Admin = Annotated[User, Depends(require_roles("super_admin", "admin"))]


class CommandIn(BaseModel):
    text: str = Field(min_length=3, max_length=8000)


@router.post("/agent/command", status_code=202,
             dependencies=[Csrf, Depends(rate_limit("agent_command", 10, 60))])
async def command(body: CommandIn, user: Admin, redis: RedisDep,
                  settings: EffectiveSettingsDep) -> dict[str, Any]:
    get_llm(settings)  # 503 right away when no AI is connected
    job_id = await commands.start_job(redis, body.text, user.id)
    return {"job_id": job_id, "status": "running"}


@router.get("/agent/command/{job_id}")
async def command_status(job_id: str, _: CurrentUser, redis: RedisDep) -> dict[str, Any]:
    if len(job_id) > 64:
        raise NotFound("Buyruq topilmadi")
    job = await commands.get_job(redis, job_id)
    if job is None:
        raise NotFound("Buyruq topilmadi yoki muddati o'tgan")
    return job


@router.get("/agent/commands")
async def command_history(_: CurrentUser, redis: RedisDep) -> list[dict[str, Any]]:
    return await commands.history(redis)


@router.get("/agent/plan")
async def plan(_: CurrentUser, db: DbDep) -> list[dict[str, Any]]:
    return await commands.upcoming_plan(db)


@router.post("/agent/plan/{item_id}/cancel", status_code=204, dependencies=[Csrf])
async def cancel_plan(item_id: uuid.UUID, _: Admin, db: DbDep) -> None:
    await commands.cancel_plan_item(db, item_id)


@router.get("/analytics/overview")
async def overview(_: CurrentUser, db: DbDep, redis: RedisDep, settings: EffectiveSettingsDep,
                   days: Annotated[int, Query(ge=1, le=30)] = 7) -> dict[str, Any]:
    return await analytics.account_overview(db, settings, days=days, redis=redis)
