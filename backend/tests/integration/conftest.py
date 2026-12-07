"""Integration fixtures: real PostgreSQL (TEST_DATABASE_URL), fake Redis, fake Google.

Run e.g.:  docker compose -f docker-compose.dev.yml up -d
           TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5433/xasan_test pytest
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

for mod in ("fastapi", "sqlalchemy", "alembic", "psycopg", "fakeredis", "httpx"):
    pytest.importorskip(mod)

if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set — integration tests need PostgreSQL", allow_module_level=True)

import fakeredis  # noqa: E402
import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.core.config import normalize_database_url  # noqa: E402
from app.integrations.google_oauth import GoogleIdentity  # noqa: E402

DB_URL = normalize_database_url(os.environ["TEST_DATABASE_URL"])
BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["database_url"] = DB_URL
    return cfg


def reset_schema() -> None:
    if "test" not in DB_URL.rsplit("/", 1)[-1]:
        raise RuntimeError("Refusing to drop schema: TEST_DATABASE_URL database name must contain 'test'")
    engine = create_engine(DB_URL, poolclass=NullPool)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()


@pytest.fixture
def migrated_db() -> Iterator[str]:
    reset_schema()
    command.upgrade(alembic_config(), "head")
    yield DB_URL


@pytest.fixture
async def db(migrated_db: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(migrated_db, poolclass=NullPool)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


class FakeGoogle:
    """Stands in for GoogleOAuthClient; enforces the nonce exactly like the real one."""

    client_id = "test-client-id.apps.googleusercontent.com"

    def __init__(self) -> None:
        self.identity = GoogleIdentity(
            sub="google-sub-1", email="admin@example.com", email_verified=True, name="Xasan", picture=None
        )

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        return f"https://accounts.google.com/o/oauth2/v2/auth?state={state}&nonce={nonce}"

    async def exchange_code(self, *, code: str, code_verifier: str) -> dict[str, str]:
        assert code_verifier
        return {"id_token": "fake"}

    async def verify_id_token(self, token: str, *, expected_nonce: str) -> GoogleIdentity:
        self.last_nonce = expected_nonce
        return self.identity


@pytest.fixture
async def app_client(migrated_db: str) -> AsyncIterator[tuple[httpx.AsyncClient, FakeGoogle]]:
    from app.api import deps
    from app.db.session import get_db
    from app.main import create_app

    app = create_app()
    engine = create_async_engine(migrated_db, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    redis = fakeredis.FakeAsyncRedis()
    google = FakeGoogle()

    async def _db() -> AsyncIterator[AsyncSession]:
        async with maker() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[deps.redis_dep] = lambda: redis
    app.dependency_overrides[deps.google_client_dep] = lambda: google

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:3000") as client:
        yield client, google
    await engine.dispose()


async def login(client: httpx.AsyncClient, google: FakeGoogle, email: str, sub: str) -> httpx.Response:
    google.identity = GoogleIdentity(sub=sub, email=email, email_verified=True, name=None, picture=None)
    start = await client.get("/api/v1/auth/google/login", params={"next": "/calendar"})
    assert start.status_code == 302, start.text
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    return await client.get("/api/v1/auth/google/callback", params={"code": "c", "state": state})
