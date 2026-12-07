"""UTC storage <-> Asia/Tashkent presentation helpers. Standard library only."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Asia/Tashkent"


def now_utc() -> datetime:
    return datetime.now(UTC)


def to_utc(value: datetime, tz: str = DEFAULT_TZ) -> datetime:
    """Naive datetimes are interpreted as local time in ``tz``."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo(tz))
    return value.astimezone(UTC)


def to_local(value: datetime, tz: str = DEFAULT_TZ) -> datetime:
    if value.tzinfo is None:
        raise ValueError("to_local expects an aware datetime (stored values are UTC)")
    return value.astimezone(ZoneInfo(tz))


def is_due(scheduled_at: datetime, now: datetime | None = None) -> bool:
    """True only when the scheduled moment has been reached — never early."""
    if scheduled_at.tzinfo is None:
        raise ValueError("scheduled_at must be timezone-aware")
    return (now or now_utc()) >= scheduled_at
