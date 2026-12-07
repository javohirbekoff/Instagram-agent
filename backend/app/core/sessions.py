"""Server-side sessions stored in Redis.

The browser cookie holds a random 256-bit session ID; Redis stores only its SHA-256 hash, so a
Redis dump cannot be replayed as cookies. Idle timeout = Redis TTL (refreshed on use);
absolute timeout is enforced from ``created_at``.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from app.core.oauth_utils import hash_token, random_token

if TYPE_CHECKING:
    from redis.asyncio import Redis

SESSION_COOKIE = "xsm_session"
CSRF_COOKIE = "xsm_csrf"
CSRF_HEADER = "X-CSRF-Token"
_PREFIX = "session:"
_USER_INDEX = "user_sessions:"


@dataclass(slots=True)
class SessionData:
    user_id: str
    role: str
    csrf_token: str
    created_at: float
    last_seen: float
    ip: str | None = None
    user_agent: str | None = None


class SessionStore:
    def __init__(self, redis: Redis, *, idle_seconds: int, absolute_seconds: int) -> None:
        self._redis = redis
        self._idle = idle_seconds
        self._absolute = absolute_seconds

    async def create(
        self, *, user_id: str, role: str, ip: str | None, user_agent: str | None
    ) -> tuple[str, SessionData]:
        sid = random_token(32)
        now = time.time()
        data = SessionData(
            user_id=user_id,
            role=role,
            csrf_token=random_token(32),
            created_at=now,
            last_seen=now,
            ip=ip,
            user_agent=(user_agent or "")[:300] or None,
        )
        key = _PREFIX + hash_token(sid)
        pipe = self._redis.pipeline()
        pipe.set(key, json.dumps(asdict(data)), ex=self._idle)
        pipe.sadd(_USER_INDEX + user_id, hash_token(sid))
        pipe.expire(_USER_INDEX + user_id, self._absolute)
        await pipe.execute()
        return sid, data

    async def get(self, sid: str | None) -> SessionData | None:
        if not sid or len(sid) > 128:
            return None
        key = _PREFIX + hash_token(sid)
        raw = await self._redis.get(key)
        if raw is None:
            return None
        data = SessionData(**json.loads(raw))
        now = time.time()
        if now - data.created_at > self._absolute:
            await self.delete(sid)
            return None
        data.last_seen = now
        await self._redis.set(key, json.dumps(asdict(data)), ex=self._idle)
        return data

    async def delete(self, sid: str) -> None:
        key_hash = hash_token(sid)
        raw = await self._redis.get(_PREFIX + key_hash)
        await self._redis.delete(_PREFIX + key_hash)
        if raw is not None:
            user_id = json.loads(raw)["user_id"]
            await self._redis.srem(_USER_INDEX + user_id, key_hash)

    async def delete_all_for_user(self, user_id: str) -> int:
        hashes = await self._redis.smembers(_USER_INDEX + user_id)
        if hashes:
            await self._redis.delete(*[_PREFIX + (h.decode() if isinstance(h, bytes) else h) for h in hashes])
        await self._redis.delete(_USER_INDEX + user_id)
        return len(hashes)
