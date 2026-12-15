"""Background scheduler that runs inside the API process.

Why not a separate Celery worker: the project runs as one Railway service without Docker,
and the only periodic jobs today are "publish due posts" and "refresh tokens". One leader is
elected per tick through a Redis lock, so several API replicas never publish the same post;
rows are additionally claimed with ``SELECT … FOR UPDATE SKIP LOCKED``.

Safety rules:
* Only rows in status ``scheduled`` are published: posts a human scheduled, or items the
  autopilot queued after passing its quality gate (see services/autopilot.py).
* A post never publishes before its time (``scheduled_at <= now``).
* A row stuck in ``publishing`` (crash mid-publish) is NOT retried blindly: it becomes
  ``manual_action_required`` so the user checks Instagram first (no duplicate posts).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import timedelta

from sqlalchemy import or_, select

from app.core.config import Settings, get_settings
from app.core.locks import LockNotAcquired, redis_lock
from app.core.redis import get_redis
from app.core.timeutil import now_utc
from app.db.session import get_async_sessionmaker
from app.models import ActivityLog, ContentItem, ScheduledPost
from app.services import instagram_service as svc
from app.services.runtime_settings import effective_settings

log = logging.getLogger("app.scheduler")

BATCH = 5
STALE_AFTER = timedelta(minutes=15)
TOKEN_REFRESH_EVERY = 6 * 3600  # seconds


async def _claim_due(db, now) -> list[ScheduledPost]:  # type: ignore[no-untyped-def]
    rows = (await db.execute(
        select(ScheduledPost)
        .where(ScheduledPost.status == "scheduled", ScheduledPost.scheduled_at <= now,
               or_(ScheduledPost.next_attempt_at.is_(None), ScheduledPost.next_attempt_at <= now))
        .order_by(ScheduledPost.scheduled_at).limit(BATCH)
        .with_for_update(skip_locked=True)
    )).scalars().all()
    for sp in rows:
        sp.status = "publishing"
        sp.attempts += 1
        sp.locked_until = now + STALE_AFTER
    await db.commit()
    return list(rows)


async def _mark_stale(db, now) -> int:  # type: ignore[no-untyped-def]
    rows = (await db.execute(
        select(ScheduledPost)
        .where(ScheduledPost.status.in_(("publishing", "container_created")),
               ScheduledPost.locked_until.is_not(None), ScheduledPost.locked_until < now)
        .with_for_update(skip_locked=True)
    )).scalars().all()
    for sp in rows:
        sp.status = "manual_action_required"
        sp.last_error = {"code": "INTERRUPTED", "message":
                         "Joylash jarayoni uzilib qoldi. Instagram'da post chiqqanini tekshiring; "
                         "dublikat bo'lmasligi uchun avtomatik qayta joylanmadi."}
        item = await db.get(ContentItem, sp.content_item_id)
        if item is not None:
            item.status = "failed"
        db.add(ActivityLog(actor_type="system", actor_id="scheduler", action="publish_interrupted",
                           entity_type="scheduled_post", entity_id=str(sp.id), level="error",
                           message=sp.last_error["message"], data={}))
    await db.commit()
    return len(rows)


async def run_once(base: Settings | None = None, *, maker=None, redis=None) -> dict[str, int]:  # type: ignore[no-untyped-def]
    """One scheduler tick. ``maker``/``redis`` can be injected by tests."""
    base = base or get_settings()
    redis = redis if redis is not None else get_redis()
    stats = {"published_attempts": 0, "stale": 0, "tokens_refreshed": 0}
    try:
        async with redis_lock(redis, "scheduler:tick", 600):
            maker = maker or get_async_sessionmaker()
            async with maker() as db:
                settings = await effective_settings(db, base)
                now = now_utc()
                stats["stale"] = await _mark_stale(db, now)
                claimed = await _claim_due(db, now)
            for sp in claimed:
                async with maker() as db:
                    row = await db.get(ScheduledPost, sp.id)
                    if row is None:
                        continue
                    try:
                        async with redis_lock(redis, f"publish:{row.instagram_account_id}", 300):
                            await svc.publish_scheduled(db, settings, row)
                    except LockNotAcquired:  # a manual publish is running: try next tick
                        row.status, row.attempts = "scheduled", max(row.attempts - 1, 0)
                        row.locked_until = None
                        await db.commit()
                    stats["published_attempts"] += 1
            if await redis.set("scheduler:token_refresh", "1", nx=True, ex=TOKEN_REFRESH_EVERY):
                async with maker() as db:
                    stats["tokens_refreshed"] = await svc.refresh_instagram_tokens(db, settings)
    except LockNotAcquired:
        pass  # another replica is the leader for this tick
    return stats


async def scheduler_loop(stop: asyncio.Event) -> None:
    interval = get_settings().scheduler_interval_seconds
    log.info("scheduler started (every %ss)", interval)
    while not stop.is_set():
        try:
            stats = await run_once()
            if any(stats.values()):
                log.info("scheduler tick", extra={"stats": stats})
        except Exception:  # never let the loop die; details go to logs (secrets are masked)
            log.exception("scheduler tick failed")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)
    log.info("scheduler stopped")
