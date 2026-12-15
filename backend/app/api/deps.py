"""Shared FastAPI dependencies: Redis, sessions, current user, RBAC, CSRF, rate limits."""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AccessDenied, CsrfFailed, NotAuthenticated
from app.core.rate_limit import check_rate_limit
from app.core.redis import get_redis
from app.core.sessions import CSRF_HEADER, SESSION_COOKIE, SessionData, SessionStore
from app.db.session import get_db
from app.integrations.google_oauth import GoogleOAuthClient
from app.models import User

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def redis_dep() -> Redis:
    return get_redis()


def settings_dep() -> Settings:
    return get_settings()


SettingsDep = Annotated[Settings, Depends(settings_dep)]
RedisDep = Annotated[Redis, Depends(redis_dep)]
DbDep = Annotated[AsyncSession, Depends(get_db)]


async def effective_settings_dep(db: DbDep, settings: SettingsDep) -> Settings:
    """Environment settings overlaid with keys the admin saved on the website."""
    from app.services.runtime_settings import effective_settings

    return await effective_settings(db, settings)


EffectiveSettingsDep = Annotated[Settings, Depends(effective_settings_dep)]


def session_store_dep(redis: RedisDep, settings: SettingsDep) -> SessionStore:
    return SessionStore(
        redis,
        idle_seconds=settings.session_idle_minutes * 60,
        absolute_seconds=settings.session_absolute_hours * 3600,
    )


SessionStoreDep = Annotated[SessionStore, Depends(session_store_dep)]


def google_client_dep(settings: SettingsDep) -> GoogleOAuthClient:
    return GoogleOAuthClient(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret.get_secret_value(),
        redirect_uri=settings.google_redirect_uri,
    )


def client_ip(request: Request) -> str | None:
    # Uvicorn runs with --proxy-headers on Railway, so request.client is the real client.
    return request.client.host if request.client else None


async def current_session(request: Request, store: SessionStoreDep) -> SessionData:
    data = await store.get(request.cookies.get(SESSION_COOKIE))
    if data is None:
        raise NotAuthenticated("Sign in required")
    return data


SessionDep = Annotated[SessionData, Depends(current_session)]


async def current_user(
    request: Request, session: SessionDep, db: DbDep, store: SessionStoreDep,
    settings: SettingsDep,
) -> User:
    import uuid

    user = await db.get(User, uuid.UUID(session.user_id))
    removed_admin = False
    if user is not None and user.role == "super_admin":
        from app.services.runtime_settings import effective_settings

        removed_admin = user.email not in (await effective_settings(db, settings)).admin_emails
    if user is None or not user.is_active or user.role != session.role or removed_admin:
        # Role change / deactivation / removal from the admin list ends the session at once.
        sid = request.cookies.get(SESSION_COOKIE)
        if sid:
            await store.delete(sid)
        raise NotAuthenticated("Session is no longer valid")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def csrf_protect(request: Request, session: SessionDep, settings: SettingsDep) -> None:
    if request.method not in UNSAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != settings.frontend_origin.rstrip("/"):
        raise CsrfFailed("Cross-origin request blocked")
    token = request.headers.get(CSRF_HEADER, "")
    if not token or not hmac.compare_digest(token, session.csrf_token):
        raise CsrfFailed("Missing or invalid CSRF token")


def require_roles(*roles: str) -> Callable[[User], Awaitable[User]]:
    allowed = set(roles)

    async def _check(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise AccessDenied("Insufficient role", details={"required": sorted(allowed)})
        return user

    return _check


def rate_limit(bucket: str, limit: int, window_seconds: int = 60) -> Callable[..., Awaitable[None]]:
    async def _limit(request: Request, redis: RedisDep) -> None:
        await check_rate_limit(redis, f"{bucket}:{client_ip(request) or 'unknown'}", limit, window_seconds)

    return _limit


SuperAdmin = Annotated[User, Depends(require_roles("super_admin"))]
Csrf = Depends(csrf_protect)
