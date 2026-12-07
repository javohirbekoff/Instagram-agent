"""Liveness (/health) and readiness (/ready: DB + Redis + migrations at head)."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import DbDep, RedisDep

log = logging.getLogger(__name__)
router = APIRouter(tags=["health"])
def _find_alembic_ini() -> Path:
    for candidate in (Path(__file__).resolve().parents[3] / "alembic.ini", Path.cwd() / "alembic.ini"):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("alembic.ini not found")


@lru_cache
def alembic_head() -> str | None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    ini = _find_alembic_ini()
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(ini.parent / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(db: DbDep, redis: RedisDep) -> JSONResponse:
    checks: dict[str, Any] = {}
    ok = True
    try:
        db_rev = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalar_one_or_none()
        checks["database"] = "ok"
        head = alembic_head()
        checks["migrations"] = "ok" if db_rev == head else f"pending (db={db_rev}, head={head})"
        ok &= db_rev == head
    except Exception as exc:  # noqa: BLE001
        log.error("Readiness DB check failed: %s", type(exc).__name__)
        checks["database"] = "unavailable"
        ok = False
    try:
        await redis.ping()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        log.error("Readiness Redis check failed: %s", type(exc).__name__)
        checks["redis"] = "unavailable"
        ok = False
    return JSONResponse({"status": "ok" if ok else "unavailable", "checks": checks},
                        status_code=200 if ok else 503)
