"""Sentinel for the n8n end-to-end tests: real API, database, packs and worker; scripted model.

``uv run python -m tests.n8n_e2e.server`` (run by ``integrations/n8n/e2e.sh``) creates or empties
the ``sentinel_n8n_e2e`` database next to ``SENTINEL_DATABASE_URL``, seeds a few documents in
both packs, and serves the API on ``E2E_HOST``:``E2E_PORT`` with the webhook secret and the
n8n tokens of ``E2E_ENV_FILE`` (default ``.env``), as ``make n8n-up`` wrote them. Anonymous
callers get nothing, as in a deployment with tokens.
"""

import asyncio
import json
import os
from pathlib import Path

import uvicorn
from sqlalchemy.engine import make_url

from app.agent.tools import CORE_TOOL_NAMES
from app.core.auth import ApiToken
from app.core.config import Settings
from app.db.session import create_engine, create_sessionmaker
from app.ingestion.pipeline import Ingestor
from app.main import create_app
from app.packs.registry import PackRegistry
from app.processing import process_document
from integrations.n8n.envfile import read_env
from tests.conftest import PACKS_DIR, REPO_ROOT
from tests.e2e_server import prepare_database, providers

SEED = {
    "it-ops": [
        ("runbook", "RB-001-pgw-db-pool-exhaustion.md"),
        ("postmortem", "PM-2026-034-pgw-pool-config.pdf"),
    ],
    "qhse": [
        ("incident_report", "INC-2026-019-montclar-presse-plieuse.pdf"),
        ("procedure", "PRO-SST-01-travail-en-hauteur.docx"),
    ],
}


async def seed(settings: Settings) -> None:
    registry = PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES)
    fake = providers()
    engine = create_engine(settings)
    async with create_sessionmaker(engine)() as session:
        ingestor = Ingestor(session, embedder=fake.embedder, chat=fake.chat)
        for pack_name, documents in SEED.items():
            pack = registry.get(pack_name)
            for document_type, name in documents:
                await process_document(
                    ingestor,
                    pack,
                    filename=name,
                    content=(pack.data_dir / document_type / name).read_bytes(),
                    document_type=document_type,
                )
    await engine.dispose()


def settings_from(env: dict[str, str], database_url: str) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        database_url=database_url,
        packs_dirs=[PACKS_DIR],
        agent_checkpointer="memory",
        mcp_http_enabled=False,
        worker_embedded=True,
        log_level="WARNING",
        webhook_secret=env["SENTINEL_WEBHOOK_SECRET"],
        api_tokens=[ApiToken.model_validate(t) for t in json.loads(env["SENTINEL_API_TOKENS"])],
        anonymous_role="none",
    )


def main() -> None:
    env = read_env(Path(os.environ.get("E2E_ENV_FILE", REPO_ROOT / ".env")))
    base = make_url(os.environ.get("SENTINEL_DATABASE_URL", Settings(_env_file=None).database_url))
    url = base.set(database="sentinel_n8n_e2e").render_as_string(hide_password=False)
    settings = settings_from(env, url)
    asyncio.run(prepare_database(url))
    asyncio.run(seed(settings))
    app = create_app(settings, providers=providers())
    uvicorn.run(
        app,
        host=os.environ.get("E2E_HOST", "127.0.0.1"),
        port=int(os.environ.get("E2E_PORT", "8766")),
    )


if __name__ == "__main__":
    main()
