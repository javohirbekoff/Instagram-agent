"""Redis sliding-window rate limiter."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.core.errors import RateLimited
from app.core.oauth_utils import random_token

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def check_rate_limit(redis: Redis, key: str, limit: int, window_seconds: int) -> None:
    """Raise ``RateLimited`` when more than ``limit`` hits happened within ``window_seconds``."""
    now = time.time()
    rkey = f"rl:{key}"
    pipe = redis.pipeline()
    pipe.zremrangebyscore(rkey, 0, now - window_seconds)
    pipe.zadd(rkey, {f"{now}:{random_token(6)}": now})
    pipe.zcard(rkey)
    pipe.expire(rkey, window_seconds)
    _, _, count, _ = await pipe.execute()
    if int(count) > limit:
        raise RateLimited(
            "Too many requests", details={"limit": limit, "window_seconds": window_seconds}
        )
