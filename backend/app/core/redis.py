"""Shared Redis clients."""

from __future__ import annotations

from functools import lru_cache

from redis import Redis as SyncRedis
from redis.asyncio import Redis

from app.core.config import get_settings


@lru_cache
def get_redis() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=False, health_check_interval=30)


@lru_cache
def get_sync_redis() -> SyncRedis:
    return SyncRedis.from_url(get_settings().redis_url, decode_responses=False)
