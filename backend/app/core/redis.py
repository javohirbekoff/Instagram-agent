"""Shared Redis clients.

``REDIS_URL=memory://`` uses an in-process fake Redis (fakeredis) — for local development
only (single process, data lost on restart). Refused in production.
"""

from __future__ import annotations

from functools import lru_cache

from redis import Redis as SyncRedis
from redis.asyncio import Redis

from app.core.config import get_settings

MEMORY_URL = "memory://"


def _is_memory() -> bool:
    settings = get_settings()
    if settings.redis_url.strip() == MEMORY_URL:
        if settings.is_production:
            raise RuntimeError("REDIS_URL=memory:// is for local development only")
        return True
    return False


@lru_cache
def get_redis() -> Redis:
    if _is_memory():
        import fakeredis

        return fakeredis.FakeAsyncRedis()
    return Redis.from_url(get_settings().redis_url, decode_responses=False, health_check_interval=30)


@lru_cache
def get_sync_redis() -> SyncRedis:
    if _is_memory():
        import fakeredis

        return fakeredis.FakeRedis()
    return SyncRedis.from_url(get_settings().redis_url, decode_responses=False)
