import json
import os
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import httpx
import httpx2
import pytest
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.tools import CORE_TOOL_NAMES
from app.core.config import Settings
from app.ingestion.pipeline import Ingestor
from app.llm.base import Message
from app.llm.factory import Providers
from app.llm.fake import HashEmbedding, ScriptedChat
from app.main import create_app
from app.mcp.server import build_server
from app.packs.loader import load_pack
from app.packs.registry import PackRegistry
from app.runtime import Runtime, open_runtime
from tests.conftest import FIXTURE_PACKS_DIR, REPO_ROOT
from tests.fakes import grounded_responder

DUMMY = load_pack(FIXTURE_PACKS_DIR / "dummy")
REGISTRY = PackRegistry.discover([FIXTURE_PACKS_DIR], CORE_TOOL_NAMES)


@pytest.fixture
async def note(db_session: AsyncSession) -> str:
    chat = ScriptedChat(['{"topic": "garden", "priority": 3}'])
    result = await Ingestor(db_session, embedder=HashEmbedding(1024), chat=chat).ingest(
        DUMMY,
        filename="garden.md",
        content=b"# Garden\n\nWater the tomatoes every evening in summer.",
        document_type="note",
    )
    return str(result.document.id)


def responder(decisions: list[str]) -> Any:
    def respond(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
        properties = (schema or {}).get("properties", {})
        if (schema or {}).get("title") == "_Plan":
            return json.dumps({"steps": ["search"]})
        if "action" in properties:
            return decisions.pop(0)
        return grounded_responder(messages, schema)

    return respond


def settings(url: str, **overrides: Any) -> Settings:
    return Settings(env="test", database_url=url, packs_dirs=[FIXTURE_PACKS_DIR], **overrides)


@asynccontextmanager
async def runtime(url: str, decisions: list[str]) -> AsyncIterator[Runtime]:
    providers = Providers(
        chat=ScriptedChat(responder=responder(decisions)), embedder=HashEmbedding(1024)
    )
    async with open_runtime(settings(url), REGISTRY, providers=providers) as rt:
        yield rt


def text(result: Any) -> Any:
    return json.loads(result.content[0].text)


async def test_tools_and_resources_in_process(postgres_url: str, note: str) -> None:
    decisions = [
        json.dumps(
            {
                "thought": "s",
                "action": "search_documents",
                "arguments": {"query": "tomatoes"},
                "answer": "",
                "evidence": [],
            }
        ),
        json.dumps(
            {
                "thought": "f",
                "action": "finish",
                "arguments": {},
                "answer": "Every evening.",
                "evidence": [2],
            }
        ),
    ]
    async with runtime(postgres_url, decisions) as rt:
        server = build_server(REGISTRY, lambda _: _fixed(rt))
        async with Client(server) as client:
            hits = await client.call_tool("dummy__search_documents", {"query": "tomatoes"})
            assert text(hits)[0]["source"] == "garden.md"
            assert hits.structured_content is not None
            assert hits.structured_content["result"][0]["source"] == "garden.md"

            echoed = await client.call_tool("dummy__echo_topic", {"topic": "x", "times": 2})
            assert text(echoed) == {"topic": "dummy:xx", "priority": 2}

            answer = text(await client.call_tool("dummy__ask", {"question": "When to water?"}))
            assert answer["found"] is True
            assert answer["citations"][0]["source_name"] == "garden.md"

            run = text(await client.call_tool("dummy__run_agent", {"task": "When to water?"}))
            assert run["status"] == "completed"
            assert run["final"]["answer"] == "Every evening."
            again = text(await client.call_tool("get_agent_run", {"run_id": run["id"]}))
            assert again["id"] == run["id"]
            missing = await client.call_tool(
                "get_agent_run", {"run_id": "00000000-0000-0000-0000-000000000000"}
            )
            assert missing.is_error

            resources = (await client.list_resources()).resources
            assert [(r.name, r.uri) for r in resources] == [
                ("garden.md", f"sentinel://dummy/documents/{note}")
            ]
            content = await client.read_resource(resources[0].uri)
            assert "Water the tomatoes" in content.contents[0].text  # type: ignore[union-attr]
            with pytest.raises(MCPError):
                await client.read_resource(
                    "sentinel://dummy/documents/00000000-0000-0000-0000-000000000000"
                )


@asynccontextmanager
async def _fixed(rt: Runtime) -> AsyncIterator[Runtime]:
    yield rt


async def test_streamable_http_endpoint(postgres_url: str, note: str) -> None:
    app = create_app(
        settings(postgres_url),
        providers=Providers(chat=ScriptedChat(), embedder=HashEmbedding(1024)),
    )
    async with app.router.lifespan_context(app):
        transport = streamable_http_client(
            "http://localhost/mcp",
            http_client=httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)),
        )
        async with Client(transport) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert "dummy__echo_topic" in names
            result = await client.call_tool("dummy__get_document", {"document": "garden"})
            assert text(result)["extracted"] == {"topic": "garden", "priority": 3}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://evil.example"
        ) as raw:
            response = await raw.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"accept": "application/json, text/event-stream"},
            )
        assert response.status_code in (403, 421)


async def test_stdio_server(postgres_url: str, note: str) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp"],
        cwd=str(REPO_ROOT),
        env={
            "SENTINEL_DATABASE_URL": postgres_url,
            "SENTINEL_PACKS_DIRS": json.dumps([str(FIXTURE_PACKS_DIR)]),
            "SENTINEL_EMBEDDING_PROVIDER": "hash",
            "SENTINEL_LOG_LEVEL": "WARNING",
            **{k: v for k, v in os.environ.items() if k.startswith("COVERAGE")},
        },
    )
    async with Client(params, read_timeout_seconds=30) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert "dummy__search_documents" in names
        hits = await client.call_tool("dummy__search_documents", {"query": "tomatoes"})
        assert text(hits)[0]["source"] == "garden.md"
