from __future__ import annotations

import logging
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.api.deps import (
    Csrf,
    CurrentUser,
    DbDep,
    RedisDep,
    SessionDep,
    SessionStoreDep,
    SettingsDep,
    client_ip,
    google_client_dep,
    rate_limit,
)
from app.core.errors import AccessDenied, AppError, ProviderNotConnected
from app.core.sessions import CSRF_COOKIE, SESSION_COOKIE
from app.integrations.google_oauth import GoogleOAuthClient
from app.schemas.users import MeOut, UserOut
from app.services.auth_service import authorize_identity, consume_state, start_google_login
from app.services.runtime_settings import effective_settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])
GoogleDep = Annotated[GoogleOAuthClient, Depends(google_client_dep)]
AuthRateLimit = Depends(rate_limit("auth", 10, 60))


def _login_error_redirect(settings_base: str, code: str, reason: str | None = None,
                          email: str | None = None) -> RedirectResponse:
    url = f"{settings_base.rstrip('/')}/?error={quote(code)}"
    if reason:
        url += f"&reason={quote(reason[:64])}"
    if email:
        url += f"&email={quote(email[:320])}"
    return RedirectResponse(url, status_code=302)


@router.get("/google/login", dependencies=[AuthRateLimit], status_code=302)
async def google_login(
    settings: SettingsDep,
    redis: RedisDep,
    google: GoogleDep,
    next: Annotated[str | None, Query(max_length=512)] = None,  # noqa: A002
) -> RedirectResponse:
    if not settings.google_configured:
        raise ProviderNotConnected("Google OAuth is not configured (GOOGLE_CLIENT_ID/SECRET)")
    start = await start_google_login(redis, google, next)
    return RedirectResponse(start.url, status_code=302)


@router.get("/google/callback", dependencies=[AuthRateLimit], status_code=302)
async def google_callback(
    request: Request,
    settings: SettingsDep,
    redis: RedisDep,
    db: DbDep,
    google: GoogleDep,
    store: SessionStoreDep,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=256)] = None,
    error: Annotated[str | None, Query(max_length=256)] = None,
) -> RedirectResponse:
    if error:
        return _login_error_redirect(settings.app_base_url, "google_denied")
    try:
        state_data = await consume_state(redis, state)
        if not code:
            return _login_error_redirect(settings.app_base_url, "missing_code")
        tokens = await google.exchange_code(code=code, code_verifier=state_data["verifier"])
        identity = await google.verify_id_token(tokens["id_token"], expected_nonce=state_data["nonce"])
        effective = await effective_settings(db, settings)  # env + admins saved on the site
        user = await authorize_identity(
            db,
            identity,
            admin_emails=effective.admin_emails,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except AppError as exc:
        log.warning("Google login failed: %s — %s", exc.code, exc.message)
        reason = exc.details.get("reason") if isinstance(exc, AccessDenied) else None
        email = exc.details.get("email") if isinstance(exc, AccessDenied) else None
        return _login_error_redirect(settings.app_base_url, exc.code.lower(), reason, email)

    sid, session = await store.create(
        user_id=str(user.id),
        role=user.role,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    response = RedirectResponse(
        settings.app_base_url.rstrip("/") + state_data.get("next", "/"), status_code=302
    )
    max_age = settings.session_absolute_hours * 3600
    response.set_cookie(
        SESSION_COOKIE, sid, max_age=max_age, httponly=True,
        secure=settings.cookie_secure, samesite="lax", path="/",
    )
    response.set_cookie(
        CSRF_COOKIE, session.csrf_token, max_age=max_age, httponly=False,
        secure=settings.cookie_secure, samesite="lax", path="/",
    )
    return response


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUser, session: SessionDep) -> MeOut:
    return MeOut(user=UserOut.model_validate(user), csrf_token=session.csrf_token)


@router.post("/logout", status_code=204, dependencies=[Csrf])
async def logout(request: Request, store: SessionStoreDep, settings: SettingsDep) -> Response:
    sid = request.cookies.get(SESSION_COOKIE)
    if sid:
        await store.delete(sid)
    response = Response(status_code=204)
    for name in (SESSION_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="lax")
    return response
