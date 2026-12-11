import asyncio

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.main import create_app
from tests.conftest import PACKS_DIR
from tests.fakes import fake_providers
from tests.integration.conftest import alembic_config as _alembic


async def _extensions(url: str) -> set[str]:
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        rows = await conn.execute(text("SELECT extname FROM pg_extension"))
        names = {r[0] for r in rows}
    await engine.dispose()
    return names


@pytest.fixture
def migrated(postgres_url: str) -> str:
    return postgres_url


async def test_upgrade_enables_extensions(migrated: str) -> None:
    assert {"vector", "unaccent"} <= await _extensions(migrated)


async def test_readiness_ok_against_real_postgres(migrated: str) -> None:
    app = create_app(
        Settings(env="test", database_url=migrated, packs_dirs=[PACKS_DIR]),
        providers=fake_providers(),
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        resp = await client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": True, "pgvector": True}


async def test_downgrade_then_upgrade_roundtrip(migrated: str) -> None:
    await asyncio.to_thread(command.downgrade, _alembic(migrated), "base")
    assert "vector" not in await _extensions(migrated)
    await asyncio.to_thread(command.upgrade, _alembic(migrated), "head")
    assert "vector" in await _extensions(migrated)
