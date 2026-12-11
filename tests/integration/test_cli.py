import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import cli
from app.core.config import Settings
from app.db.models import Document
from tests.conftest import PACKS_DIR
from tests.fakes import fake_providers


async def test_ingest_samples_is_idempotent(
    postgres_url: str,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = Settings(env="test", database_url=postgres_url, packs_dirs=[PACKS_DIR])
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "build_providers", lambda _: fake_providers())

    assert await cli.ingest_samples(["qhse"]) == 0
    first = capsys.readouterr().out.splitlines()
    assert len(first) == 15
    assert all(" created " in line for line in first)

    assert await cli.ingest_samples(["qhse"]) == 0
    assert all(" unchanged " in line for line in capsys.readouterr().out.splitlines())
    count = await db_session.scalar(select(func.count()).select_from(Document))
    assert count == 15
