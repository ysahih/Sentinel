"""Backend for the browser tests: real API, database and packs; scripted model, hash embeddings.

``uv run python -m tests.e2e_server`` creates (or empties) the ``sentinel_e2e`` database next to
the one in ``SENTINEL_DATABASE_URL``, seeds a few it-ops documents, then serves the API and the
built UI on ``E2E_PORT`` (default 8765). No model or API key is needed.
"""

import asyncio
import json
import os
import re
from collections.abc import Sequence
from typing import Any

import asyncpg
import uvicorn
from alembic import command
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.agent.tools import CORE_TOOL_NAMES
from app.core.auth import ApiToken, hash_token
from app.core.config import Settings
from app.db.session import create_engine, create_sessionmaker
from app.ingestion.pipeline import Ingestor
from app.llm.base import Message
from app.llm.factory import Providers
from app.llm.fake import HashEmbedding, ScriptedChat
from app.main import create_app
from app.packs.registry import PackRegistry
from app.processing import process_document
from tests.conftest import PACKS_DIR, REPO_ROOT
from tests.fakes import fields_responder
from tests.integration.conftest import alembic_config

VIEWER_TOKEN = "e2e-viewer-token"

SEED = [
    ("runbook", "RB-001-pgw-db-pool-exhaustion.md"),
    ("postmortem", "PM-2026-034-pgw-pool-config.pdf"),
    ("policy", "POL-001-slo-error-budget.docx"),
]
UNANSWERABLE = re.compile(r"unicorn|licorne", re.I)
OK_STEP = re.compile(r"\[step (\d+)\] (\w+)\(.*?\) -> ok")
PLAN = ["Search the documents", "Raise an alert if a step was missed"]
ALERT_MESSAGE = "PM-2026-034 skipped step 3 of RB-001 (check recent changes first)"


def e2e_responder(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
    """Plays a careful model: search, propose one alert, then answer from the evidence."""
    schema = schema or {}
    if schema.get("title") == "_LLMAnswer" and UNANSWERABLE.search(messages[-1].content):
        return json.dumps({"answer": "", "found": False, "confidence": "high", "citations": []})
    if schema.get("title") == "_Plan":
        return json.dumps({"steps": PLAN})
    if "action" not in schema.get("properties", {}):
        return fields_responder(messages, schema)
    transcript = messages[-1].content
    decision: dict[str, Any]
    if "Observations so far" not in transcript:
        decision = {
            "thought": "Find what the runbook and the postmortem say about the pool.",
            "action": "search_documents",
            "arguments": {"query": "connection pool exhausted recent changes"},
        }
    elif "create_alert(" not in transcript:
        decision = {
            "thought": "The postmortem shows the recent-changes check was skipped.",
            "action": "create_alert",
            "arguments": {"severity": "high", "message": ALERT_MESSAGE},
        }
    else:
        found = OK_STEP.findall(transcript)
        evidence = [int(step) for step, tool in found if tool != "create_alert"]
        decision = {
            "thought": "Enough evidence to answer.",
            "action": "finish",
            "answer": "Step 3 of RB-001, checking recent changes first, was skipped.",
            "evidence": evidence[:1],
        }
    return json.dumps({"arguments": {}, "answer": "", "evidence": [], **decision})


def providers() -> Providers:
    return Providers(chat=ScriptedChat(responder=e2e_responder), embedder=HashEmbedding(1024))


async def prepare_database(url: str) -> None:
    target = make_url(url)
    admin = target.set(drivername="postgresql", database="postgres").render_as_string(False)
    connection = await asyncpg.connect(admin)
    try:
        exists = await connection.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", target.database
        )
        if not exists:
            await connection.execute(f'CREATE DATABASE "{target.database}"')
    finally:
        await connection.close()
    await asyncio.to_thread(command.upgrade, alembic_config(url), "head")
    engine = create_engine(Settings(database_url=url))
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE documents, agent_runs, alerts, jobs CASCADE"))
    await engine.dispose()


async def seed(settings: Settings) -> None:
    registry = PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES)
    pack = registry.get("it-ops")
    fake = providers()
    engine = create_engine(settings)
    async with create_sessionmaker(engine)() as session:
        ingestor = Ingestor(session, embedder=fake.embedder, chat=fake.chat)
        for document_type, name in SEED:
            path = pack.data_dir / document_type / name
            await process_document(
                ingestor,
                pack,
                filename=name,
                content=path.read_bytes(),
                document_type=document_type,
            )
    await engine.dispose()


def main() -> None:
    base = make_url(os.environ.get("SENTINEL_DATABASE_URL", Settings().database_url))
    url = base.set(database="sentinel_e2e").render_as_string(hide_password=False)
    settings = Settings(
        _env_file=None,
        env="test",
        database_url=url,
        packs_dirs=[PACKS_DIR],
        agent_checkpointer="memory",
        mcp_http_enabled=False,
        web_dist_dir=REPO_ROOT / "web" / "dist",
        log_level="WARNING",
        # anonymous visitors keep every role; the token lets the sign-in test act as a viewer
        api_tokens=[ApiToken(name="e2e-viewer", role="viewer", sha256=hash_token(VIEWER_TOKEN))],
        anonymous_role="approver",
    )
    asyncio.run(prepare_database(url))
    asyncio.run(seed(settings))
    app = create_app(settings, providers=providers())
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("E2E_PORT", "8765")))


if __name__ == "__main__":
    main()
