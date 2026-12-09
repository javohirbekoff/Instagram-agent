"""Redis distributed locks for API (async) and workers (sync).

Release is token-checked with WATCH/MULTI (optimistic transaction) instead of a Lua script, so
it works on real Redis *and* on the in-memory fakeredis used for local development
(fakeredis has no EVAL without the optional Lua runtime).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING, Any

from redis.exceptions import WatchError

from app.core.oauth_utils import random_token

if TYPE_CHECKING:
    from redis import Redis as SyncRedis
    from redis.asyncio import Redis


class LockNotAcquired(Exception):
    pass


def _matches(value: Any, token: str) -> bool:
    return value == token or value == token.encode()


async def _release(redis: Redis, key: str, token: str) -> None:
    async with redis.pipeline(transaction=True) as pipe:
        try:
            await pipe.watch(key)
            if _matches(await pipe.get(key), token):
                pipe.multi()
                pipe.delete(key)
                await pipe.execute()
            else:
                await pipe.unwatch()
        except WatchError:
            pass  # key changed (expired and re-acquired by someone else) — not ours to delete


def _release_sync(redis: SyncRedis, key: str, token: str) -> None:
    with redis.pipeline(transaction=True) as pipe:
        try:
            pipe.watch(key)
            if _matches(pipe.get(key), token):
                pipe.multi()
                pipe.delete(key)
                pipe.execute()
            else:
                pipe.unwatch()
        except WatchError:
            pass


@asynccontextmanager
async def redis_lock(redis: Redis, name: str, ttl_seconds: int) -> AsyncIterator[str]:
    key, token = f"lock:{name}", random_token(16)
    if not await redis.set(key, token, nx=True, ex=ttl_seconds):
        raise LockNotAcquired(name)
    try:
        yield token
    finally:
        await _release(redis, key, token)


@contextmanager
def redis_lock_sync(redis: SyncRedis, name: str, ttl_seconds: int) -> Iterator[str]:
    key, token = f"lock:{name}", random_token(16)
    if not redis.set(key, token, nx=True, ex=ttl_seconds):
        raise LockNotAcquired(name)
    try:
        yield token
    finally:
        _release_sync(redis, key, token)
