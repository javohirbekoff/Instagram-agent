"""Redis distributed locks (token-checked release) for API (async) and workers (sync)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING

from app.core.oauth_utils import random_token

if TYPE_CHECKING:
    from redis import Redis as SyncRedis
    from redis.asyncio import Redis

_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


class LockNotAcquired(Exception):
    pass


@asynccontextmanager
async def redis_lock(redis: Redis, name: str, ttl_seconds: int) -> AsyncIterator[str]:
    token = random_token(16)
    acquired = await redis.set(f"lock:{name}", token, nx=True, ex=ttl_seconds)
    if not acquired:
        raise LockNotAcquired(name)
    try:
        yield token
    finally:
        await redis.eval(_RELEASE_LUA, 1, f"lock:{name}", token)


@contextmanager
def redis_lock_sync(redis: SyncRedis, name: str, ttl_seconds: int) -> Iterator[str]:
    token = random_token(16)
    if not redis.set(f"lock:{name}", token, nx=True, ex=ttl_seconds):
        raise LockNotAcquired(name)
    try:
        yield token
    finally:
        redis.eval(_RELEASE_LUA, 1, f"lock:{name}", token)
