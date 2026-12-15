"""Shared "Claude limit is used up" marker.

When the subscription limit is hit, every part of the agent (autopilot, auto-replies,
learning) would keep calling Claude and failing every minute. One Redis key remembers the
reset time so they all wait quietly until then.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from app.core.timeutil import now_utc
from app.integrations.llm.base import LLMLimitError

KEY = "llm:limit"
FALLBACK = timedelta(hours=1)


def until_of(exc: LLMLimitError, now: datetime | None = None) -> datetime:
    now = now or now_utc()
    at = exc.resets_at
    if at is None or at <= now or at - now > timedelta(days=8):
        return now + FALLBACK
    return at + timedelta(minutes=2)


async def note(redis: Any, exc: LLMLimitError, now: datetime | None = None) -> datetime:
    now = now or now_utc()
    until = until_of(exc, now)
    ttl = max(int((until - now).total_seconds()), 60)
    await redis.set(KEY, json.dumps({"until": until.isoformat(), "message": exc.message}),
                    ex=ttl)
    return until


async def active(redis: Any) -> dict[str, Any] | None:
    """{"until": iso, "message": str} while the limit is used up, else None."""
    raw = await redis.get(KEY)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None
