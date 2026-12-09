import time

import pytest

fakeredis = pytest.importorskip("fakeredis")

from app.core.errors import RateLimited  # noqa: E402
from app.core.locks import LockNotAcquired, redis_lock  # noqa: E402
from app.core.oauth_utils import hash_token  # noqa: E402
from app.core.rate_limit import check_rate_limit  # noqa: E402
from app.core.sessions import SessionStore  # noqa: E402


@pytest.fixture
def redis():  # type: ignore[no-untyped-def]
    return fakeredis.FakeAsyncRedis()


async def test_session_lifecycle(redis) -> None:  # type: ignore[no-untyped-def]
    store = SessionStore(redis, idle_seconds=60, absolute_seconds=3600)
    sid, data = await store.create(user_id="u1", role="admin", ip="1.2.3.4", user_agent="ua")
    # raw session ID is never stored as a key
    assert await redis.get("session:" + sid) is None
    assert await redis.get("session:" + hash_token(sid)) is not None
    got = await store.get(sid)
    assert got is not None and got.csrf_token == data.csrf_token
    await store.delete(sid)
    assert await store.get(sid) is None


async def test_session_absolute_expiry(redis, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    store = SessionStore(redis, idle_seconds=60, absolute_seconds=10)
    sid, _ = await store.create(user_id="u1", role="admin", ip=None, user_agent=None)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 11)
    assert await store.get(sid) is None


async def test_delete_all_for_user(redis) -> None:  # type: ignore[no-untyped-def]
    store = SessionStore(redis, idle_seconds=60, absolute_seconds=3600)
    s1, _ = await store.create(user_id="u1", role="viewer", ip=None, user_agent=None)
    s2, _ = await store.create(user_id="u1", role="viewer", ip=None, user_agent=None)
    assert await store.delete_all_for_user("u1") == 2
    assert await store.get(s1) is None and await store.get(s2) is None


async def test_rate_limit(redis) -> None:  # type: ignore[no-untyped-def]
    for _ in range(3):
        await check_rate_limit(redis, "k", limit=3, window_seconds=60)
    with pytest.raises(RateLimited):
        await check_rate_limit(redis, "k", limit=3, window_seconds=60)


async def test_lock_exclusive(redis) -> None:  # type: ignore[no-untyped-def]
    async with redis_lock(redis, "publish:1", 30):
        with pytest.raises(LockNotAcquired):
            async with redis_lock(redis, "publish:1", 30):
                pass
    async with redis_lock(redis, "publish:1", 30):
        pass
    assert await redis.get("lock:publish:1") is None  # released


async def test_lock_does_not_delete_someone_elses_lock(redis) -> None:  # type: ignore[no-untyped-def]
    async with redis_lock(redis, "publish:2", 30):
        await redis.set("lock:publish:2", "other-owner")  # simulate expiry + re-acquire
    assert await redis.get("lock:publish:2") == b"other-owner"
