from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import mask_mapping
from app.core.oauth_utils import hash_token
from app.models import AuditEvent


def record_audit(
    db: AsyncSession,
    event_type: str,
    *,
    actor_user_id: uuid.UUID | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    data: dict[str, Any] | None = None,
) -> AuditEvent:
    """Add an audit event to the current transaction (caller commits). IPs are stored hashed."""
    event = AuditEvent(
        event_type=event_type,
        actor_user_id=actor_user_id,
        ip_hash=hash_token(ip) if ip else None,
        user_agent=(user_agent or "")[:300] or None,
        data=mask_mapping(data or {}),
    )
    db.add(event)
    return event
