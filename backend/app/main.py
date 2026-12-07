"""FastAPI application factory."""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.deps import SuperAdmin
from app.api.error_handlers import register_error_handlers
from app.api.v1 import health
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.redis import get_redis
from app.db.session import get_async_engine

log = logging.getLogger("app")
WEB_DIR = Path(__file__).resolve().parent / "web"
DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' https: data: blob:; connect-src 'self'; frame-ancestors 'none'; "
    "base-uri 'self'; form-action 'self' https://accounts.google.com"
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cache-Control": "no-store",
}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    log.info("API starting")
    yield
    log.info("API shutting down: closing pools")
    await get_redis().aclose()
    await get_async_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="XASAN AI SOCIAL MANAGER API",
        version="0.2.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # served below, protected in production
    )

    if settings.frontend_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[settings.frontend_origin],
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-CSRF-Token"],
        )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if settings.cookie_secure:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=63072000; includeSubDomains"
            )
        return response

    register_error_handlers(app)
    app.include_router(health.router)  # /health, /ready for Railway
    app.include_router(api_router)

    # ---- Web dashboard (same origin as the API: one Railway service) ----
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def dashboard() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers={"Content-Security-Policy": DASHBOARD_CSP})

    if settings.is_production:

        @app.get("/api/openapi.json", include_in_schema=False)
        async def openapi_protected(_: SuperAdmin) -> JSONResponse:
            return JSONResponse(app.openapi())

        @app.get("/api/docs", include_in_schema=False)
        async def docs_protected(_: SuperAdmin) -> HTMLResponse:
            return get_swagger_ui_html(openapi_url="/api/openapi.json", title="API docs")

    else:

        @app.get("/api/openapi.json", include_in_schema=False)
        async def openapi_public() -> JSONResponse:
            return JSONResponse(app.openapi())

        @app.get("/api/docs", include_in_schema=False)
        async def docs_public() -> HTMLResponse:
            return get_swagger_ui_html(openapi_url="/api/openapi.json", title="API docs")

    return app


app = create_app()
