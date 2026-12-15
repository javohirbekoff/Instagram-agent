"""Agent activity feed: what the agent, the scheduler and users actually did (from activity_logs)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import delete, select

from app.api.deps import Csrf, CurrentUser, DbDep, SuperAdmin
from app.models import ActivityLog

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get("")
async def activity(_: CurrentUser, db: DbDep,
                   limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(ActivityLog).where(ActivityLog.level != "debug")
        .order_by(ActivityLog.created_at.desc()).limit(limit)
    )).scalars().all()
    return [{
        "id": str(r.id), "at": r.created_at.isoformat(), "actor": r.actor_type,
        "action": r.action, "level": r.level, "message": r.message,
        "permalink": (r.data or {}).get("permalink"),
    } for r in rows]


@router.delete("", dependencies=[Csrf])
async def clear_activity(_: SuperAdmin, db: DbDep) -> dict[str, int]:
    """Empty the activity feed. Posts, plans, settings and statistics are not touched."""
    res = await db.execute(delete(ActivityLog))
    await db.commit()
    return {"deleted": int(res.rowcount or 0)}
