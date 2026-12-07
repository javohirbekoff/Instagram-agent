"""Login orchestration: OAuth state handling + admin authorization rules."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AccessDenied, GoogleOAuthError
from app.core.oauth_utils import pkce_pair, random_token, safe_next_path
from app.core.timeutil import now_utc
from app.integrations.google_oauth import GoogleIdentity, GoogleOAuthClient
from app.models import AdminAccount, User
from app.services.audit import record_audit

if TYPE_CHECKING:
    from redis.asyncio import Redis

_STATE_PREFIX = "oauth:google:"
STATE_TTL_SECONDS = 600


@dataclass(slots=True)
class LoginStart:
    url: str
    state: str


async def start_google_login(redis: Redis, client: GoogleOAuthClient, next_path: str | None) -> LoginStart:
    state = random_token(32)
    nonce = random_token(32)
    verifier, challenge = pkce_pair()
    await redis.set(
        _STATE_PREFIX + state,
        json.dumps({"nonce": nonce, "verifier": verifier, "next": safe_next_path(next_path)}),
        ex=STATE_TTL_SECONDS,
    )
    return LoginStart(
        url=client.authorization_url(state=state, nonce=nonce, code_challenge=challenge),
        state=state,
    )


async def consume_state(redis: Redis, state: str | None) -> dict[str, str]:
    """One-time use: GETDEL so a replayed callback fails."""
    if not state or len(state) > 128:
        raise GoogleOAuthError("Missing or malformed OAuth state")
    raw = await redis.getdel(_STATE_PREFIX + state)
    if raw is None:
        raise GoogleOAuthError("OAuth state expired or already used")
    data: dict[str, str] = json.loads(raw)
    return data


async def authorize_identity(
    db: AsyncSession,
    identity: GoogleIdentity,
    *,
    admin_email: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> User:
    """Apply the access policy. Commits on success; records audit events either way.

    * Only ``admin_email`` (verified) becomes super admin.
    * Any other Google account must have been invited (exists + active) beforehand.
    * A Google ``sub`` bound to a user can never switch to another Google account.
    """

    async def deny(reason: str) -> AccessDenied:
        await db.rollback()  # discard any partial user changes; keep only the audit event
        record_audit(
            db,
            "login_denied",
            ip=ip,
            user_agent=user_agent,
            data={"email": identity.email, "reason": reason},
        )
        await db.commit()
        return AccessDenied("This Google account is not allowed to sign in", details={"reason": reason})

    if not identity.email_verified:
        raise await deny("email_not_verified")

    user = (await db.execute(select(User).where(User.email == identity.email))).scalar_one_or_none()
    is_admin_email = bool(admin_email) and identity.email == admin_email

    if is_admin_email:
        existing_sa = (
            await db.execute(select(User).where(User.role == "super_admin"))
        ).scalar_one_or_none()
        if existing_sa is not None and existing_sa.email != identity.email:
            raise await deny("super_admin_already_bound_to_other_email")
        if user is None:
            user = User(email=identity.email, role="super_admin")
            db.add(user)
        user.role = "super_admin"
        user.is_active = True
    else:
        if user is None:
            raise await deny("not_invited")
        if not user.is_active:
            raise await deny("deactivated")
        if user.role == "super_admin":
            # Defensive: super admin must always match GOOGLE_ADMIN_EMAIL.
            raise await deny("super_admin_email_mismatch")

    if user.google_sub is not None and user.google_sub != identity.sub:
        raise await deny("google_sub_mismatch")

    user.google_sub = identity.sub
    user.name = identity.name or user.name
    user.avatar_url = identity.picture or user.avatar_url
    user.last_login_at = now_utc()
    await db.flush()

    if user.role == "super_admin":
        workspace = (
            await db.execute(select(AdminAccount).where(AdminAccount.owner_user_id == user.id))
        ).scalar_one_or_none()
        if workspace is None:
            db.add(AdminAccount(owner_user_id=user.id, name="XASAN AI SOCIAL MANAGER"))

    record_audit(db, "login_success", actor_user_id=user.id, ip=ip, user_agent=user_agent)
    await db.commit()
    await db.refresh(user)
    return user
