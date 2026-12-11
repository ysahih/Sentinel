import json
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.context import ToolContext, ToolError
from app.agent.core_tools import CORE_TOOLS
from app.core.config import Settings
from app.db.models import AgentRun, Alert
from app.ingestion.pipeline import Ingestor
from app.llm.factory import Providers
from app.llm.fake import HashEmbedding, ScriptedChat
from app.main import create_app
from app.packs.loader import load_pack
from app.retrieval.search import HybridSearcher
from tests.conftest import FIXTURE_PACKS_DIR

DUMMY = load_pack(FIXTURE_PACKS_DIR / "dummy")
NOTES = {
    "shopping-list.md": "# Shopping\n\nBuy apples and pears for the weekend.",
    "shopping-plan.md": "# Plan\n\nThe weekly shopping happens on Saturday morning.",
    "garden.md": "# Garden\n\nWater the tomatoes every evening in summer.",
    "tools.md": "# REF-42 Tools\n\nSharpen the shears before spring.",
}


@pytest.fixture
async def notes(db_session: AsyncSession) -> AsyncSession:
    for name, body in NOTES.items():
        chat = ScriptedChat(['{"topic": "home", "priority": 2}'])
        ingestor = Ingestor(db_session, embedder=HashEmbedding(1024), chat=chat)
        await ingestor.ingest(DUMMY, filename=name, content=body.encode(), document_type="note")
    return db_session


def ctx_for(session: AsyncSession, chat: ScriptedChat | None = None) -> ToolContext:
    return ToolContext(
        pack=DUMMY,
        session=session,
        searcher=HybridSearcher(session, HashEmbedding(1024)),
        chat=chat,
    )


async def test_context_document_helpers(notes: AsyncSession) -> None:
    ctx = ctx_for(notes)
    records = await ctx.list_documents(document_type="note")
    assert [r.source_name for r in records] == sorted(NOTES)
    assert await ctx.list_documents(fields={"priority": 9}) == []

    garden = await ctx.find_document("garden")
    assert (await ctx.find_document(str(garden.id))).source_name == "garden.md"
    assert (await ctx.find_document("shopping-list")).source_name == "shopping-list.md"
    loose = await ctx.find_document("REF-42 garden tools inventory (approximate title)")
    assert loose.source_name == "tools.md"
    with pytest.raises(ToolError, match="ambiguous"):
        await ctx.find_document("shopping")
    with pytest.raises(ToolError, match="no document of type 'report'"):
        await ctx.find_document("garden", document_type="report")

    text = await ctx.read_document("garden.md")
    assert "Water the tomatoes" in text.text
    assert text.pages[0].text.startswith("[Garden]")
    assert (await ctx.read_document(garden, pages=[7])).pages == []


async def test_core_tools(notes: AsyncSession) -> None:
    ctx = ctx_for(notes)
    hits = await CORE_TOOLS["search_documents"].invoke(
        ctx, {"query": "tomatoes evening", "top_k": 2}
    )
    assert hits[0].source == "garden.md"
    doc = await CORE_TOOLS["get_document"].invoke(ctx, {"document": "garden"})
    assert doc.extracted == {"topic": "home", "priority": 2}
    created = await CORE_TOOLS["create_alert"].invoke(
        ctx, {"severity": "high", "message": "Garden needs water", "document": "garden"}
    )
    alert = await notes.get(Alert, uuid.UUID(created.alert_id))
    assert alert is not None
    assert (alert.source, alert.pack, alert.document_id) == (
        "agent",
        "dummy",
        uuid.UUID(doc.document_id),
    )
    assert CORE_TOOLS["create_alert"].write


def plan() -> str:
    return json.dumps({"steps": ["search", "alert", "answer"]})


def call(action: str, **arguments: Any) -> str:
    return json.dumps({"thought": action, "action": action, "arguments": arguments})


def finish(answer: str, evidence: Sequence[int]) -> str:
    return json.dumps(
        {
            "thought": "done",
            "action": "finish",
            "arguments": {},
            "answer": answer,
            "evidence": list(evidence),
        }
    )


AppFactory = Callable[[ScriptedChat], Any]


@pytest.fixture
def agent_api(postgres_url: str, notes: AsyncSession) -> AppFactory:
    @asynccontextmanager
    async def factory(chat: ScriptedChat) -> AsyncIterator[AsyncClient]:
        app = create_app(
            Settings(env="test", database_url=postgres_url, packs_dirs=[FIXTURE_PACKS_DIR]),
            providers=Providers(chat=chat, embedder=HashEmbedding(1024)),
        )
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
        ):
            yield client

    return factory


async def test_run_without_write_completes(agent_api: AppFactory) -> None:
    chat = ScriptedChat(
        [
            plan(),
            call("search_documents", query="tomatoes"),
            finish("Water them every evening.", [2]),
        ]
    )
    async with agent_api(chat) as api:
        response = await api.post(
            "/packs/dummy/agent/runs", json={"task": "When to water tomatoes?", "wait": True}
        )
        assert response.status_code == 200
        run = response.json()
        assert run["status"] == "completed"
        assert run["final"]["answer"] == "Water them every evening."
        assert run["final"]["grounded"] is True
        assert [s["kind"] for s in run["steps"]] == [
            "plan",
            "decision",
            "tool",
            "decision",
            "verify",
            "respond",
        ]
        assert run["steps"][2]["output"][0]["source"] == "garden.md"
        assert run["usage"]["tool_calls"] == 1
        assert run["usage"]["cost_usd"] == 0.0
        assert run["model"] == "fake/scripted"

        listed = await api.get("/packs/dummy/agent/runs")
        assert [r["id"] for r in listed.json()] == [run["id"]]


async def test_write_action_waits_for_approval_across_restart(
    agent_api: AppFactory, notes: AsyncSession
) -> None:
    chat = ScriptedChat(
        [
            plan(),
            call(
                "create_alert", severity="medium", message="Tomatoes need water", document="garden"
            ),
            finish("Alert raised.", [4]),
        ]
    )
    async with agent_api(chat) as api:
        started = await api.post(
            "/packs/dummy/agent/runs", json={"task": "Raise an alert about watering", "wait": True}
        )
        assert started.status_code == 202
        run = started.json()
        assert run["status"] == "awaiting_approval"
        assert run["pending_action"]["tool"] == "create_alert"
        assert run["pending_action"]["arguments"]["message"] == "Tomatoes need water"
        assert (await notes.scalars(select(Alert))).all() == []

    async with agent_api(chat) as api:  # a new process: state comes from the Postgres checkpointer
        approved = await api.post(
            f"/agent/runs/{run['id']}/approval",
            json={"approved": True, "comment": "go", "wait": True},
        )
        body = approved.json()
        assert body["status"] == "completed", body
        assert body["final"]["grounded"] is True
        kinds = [s["kind"] for s in body["steps"]]
        assert kinds == [
            "plan",
            "decision",
            "verify",
            "approval",
            "tool",
            "decision",
            "verify",
            "respond",
        ]
        alerts = (await notes.scalars(select(Alert))).all()
        assert [(a.message, a.run_id) for a in alerts] == [
            ("Tomatoes need water", uuid.UUID(run["id"]))
        ]

        again = await api.post(f"/agent/runs/{run['id']}/approval", json={"approved": True})
        assert again.status_code == 409


async def test_rejected_action_is_not_executed(agent_api: AppFactory, notes: AsyncSession) -> None:
    chat = ScriptedChat(
        [plan(), call("create_alert", severity="low", message="Not needed"), finish("Skipped.", [])]
    )
    async with agent_api(chat) as api:
        run = (
            await api.post("/packs/dummy/agent/runs", json={"task": "alert", "wait": True})
        ).json()
        rejected = await api.post(
            f"/agent/runs/{run['id']}/approval", json={"approved": False, "wait": True}
        )
        assert rejected.json()["status"] == "completed"
        assert rejected.json()["final"]["grounded"] is False
    assert (await notes.scalars(select(Alert))).all() == []


async def test_failed_run_and_errors(agent_api: AppFactory, notes: AsyncSession) -> None:
    async with agent_api(ScriptedChat(["garbage", "garbage"])) as api:
        run = (
            await api.post("/packs/dummy/agent/runs", json={"task": "anything", "wait": True})
        ).json()
        assert run["status"] == "failed"
        assert "did not match" in run["error"]
        assert (await api.get(f"/agent/runs/{uuid.uuid4()}")).status_code == 404
        missing = await api.post(f"/agent/runs/{uuid.uuid4()}/approval", json={"approved": True})
        assert missing.status_code == 404
        assert (await api.post("/packs/nope/agent/runs", json={"task": "abc"})).status_code == 404
        assert (await api.post("/packs/dummy/agent/runs", json={"task": ""})).status_code == 422


async def test_runs_left_running_are_failed_on_startup(
    agent_api: AppFactory, notes: AsyncSession
) -> None:
    stale = AgentRun(
        pack="dummy",
        task="t",
        status="running",
        model="m",
        step_count=0,
        input_tokens=0,
        output_tokens=0,
        llm_latency_ms=0,
    )
    notes.add(stale)
    await notes.commit()
    async with agent_api(ScriptedChat()) as api:
        body = (await api.get(f"/agent/runs/{stale.id}")).json()
    assert body["status"] == "failed"
    assert body["error"] == "interrupted by a server restart"
