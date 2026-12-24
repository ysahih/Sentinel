from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentRun, AgentStep, Alert, Document

NOW = datetime.now(UTC)


def run(status: str, *, days_ago: int = 0, pack: str = "dummy", **fields: Any) -> AgentRun:
    created = NOW - timedelta(days=days_ago)
    return AgentRun(
        pack=pack, task="secret task", status=status, model="m", created_at=created, **fields
    )


def document(name: str, *, status: str = "ok", days_ago: int = 0) -> Document:
    return Document(
        pack="dummy",
        source_name=name,
        document_type="note",
        format="md",
        content_hash=name,
        size_bytes=1,
        language="en",
        extraction_status=status,
        created_at=NOW - timedelta(days=days_ago),
    )


async def test_an_unused_pack_reports_zeros(api: AsyncClient) -> None:
    body = (await api.get("/packs/dummy/insights")).json()
    assert body["agent"]["runs"] == 0
    assert body["agent"]["median_model_ms"] is None
    assert body["reviews"] == {"approved": 0, "rejected": 0}
    assert body["alerts"]["open_by_severity"] == {}
    assert len(body["daily"]) == 7
    assert body["daily"][-1]["day"] == datetime.now(UTC).date().isoformat()


async def test_runs_are_counted_by_outcome_and_day(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    db_session.add_all(
        [
            run("completed", final={"grounded": True}, llm_latency_ms=1000, input_tokens=5),
            run("completed", final={"grounded": False}, llm_latency_ms=3000, output_tokens=7),
            run("failed", days_ago=1, llm_latency_ms=90_000),
            run("awaiting_approval"),
            run("completed", days_ago=8, llm_latency_ms=50_000),  # before the period
            run("completed", pack="it-ops"),  # another pack
        ]
    )
    await db_session.commit()

    response = await api.get("/packs/dummy/insights")
    body = response.json()
    assert body["agent"] == {
        "runs": 4,
        "completed": 2,
        "failed": 1,
        "awaiting_approval": 1,
        "grounded": 1,
        "median_model_ms": 2000,
        "tokens": 12,
    }
    yesterday, today = body["daily"][-2:]
    assert (today["completed"], today["failed"], today["unfinished"]) == (2, 0, 1)
    assert (yesterday["completed"], yesterday["failed"]) == (0, 1)
    assert "secret" not in response.text

    longer = (await api.get("/packs/dummy/insights", params={"days": 30})).json()
    assert longer["agent"]["runs"] == 5


async def test_reviews_alerts_and_documents(api: AsyncClient, db_session: AsyncSession) -> None:
    parent = run("completed")
    db_session.add(parent)
    await db_session.flush()
    db_session.add_all(
        [
            *(
                AgentStep(run_id=parent.id, index=i, kind="approval", input={"approved": ok})
                for i, ok in enumerate([True, True, False])
            ),
            AgentStep(run_id=parent.id, index=3, kind="tool", input={"approved": True}),
            Alert(pack="dummy", severity="high", message="a", source="rule", status="resolved"),
            Alert(pack="dummy", severity="high", message="b", source="rule"),
            Alert(
                pack="dummy",
                severity="low",
                message="old",
                source="rule",
                created_at=NOW - timedelta(days=60),
            ),
            document("new.md"),
            document("old.md", status="failed", days_ago=60),
        ]
    )
    await db_session.commit()

    body = (await api.get("/packs/dummy/insights")).json()
    assert body["reviews"] == {"approved": 2, "rejected": 1}
    assert body["alerts"] == {
        "raised": 2,
        "resolved": 1,
        "open_by_severity": {"high": 1, "low": 1},  # the old alert still needs someone
    }
    assert body["documents"] == {"total": 2, "added": 1, "extraction_failed": 1}


async def test_the_period_is_bounded_and_the_pack_must_exist(api: AsyncClient) -> None:
    assert (await api.get("/packs/dummy/insights", params={"days": 0})).status_code == 422
    assert (await api.get("/packs/dummy/insights", params={"days": 91})).status_code == 422
    assert (await api.get("/packs/none/insights")).status_code == 404
