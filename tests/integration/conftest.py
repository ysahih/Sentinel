import asyncio
from collections.abc import AsyncIterator, Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from testcontainers.community.postgres import PostgresContainer

from app.agent.checkpoint import open_checkpointer
from app.core.config import Settings
from app.main import create_app
from tests.conftest import FIXTURE_PACKS_DIR, PACKS_DIR
from tests.fakes import fake_providers


def alembic_config(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        command.upgrade(alembic_config(url), "head")
        asyncio.run(_create_checkpoint_tables(url))
        yield url


async def _create_checkpoint_tables(url: str) -> None:
    """Up front, because the checkpointer's concurrent index build waits for open transactions."""
    async with open_checkpointer(Settings(database_url=url, agent_checkpointer="postgres")):
        pass


@pytest.fixture
async def db_session(postgres_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(postgres_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE documents, agent_runs, alerts, jobs, erasures CASCADE"))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def api_app(postgres_url: str, db_session: AsyncSession) -> AsyncIterator[FastAPI]:
    app = create_app(
        Settings(
            env="test",
            database_url=postgres_url,
            packs_dirs=[PACKS_DIR, FIXTURE_PACKS_DIR],
            max_upload_mb=1,
            mcp_http_enabled=False,
        ),
        providers=fake_providers(),
    )
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def api(api_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=api_app), base_url="http://t") as client:
        yield client


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)
