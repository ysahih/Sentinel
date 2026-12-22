import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, ValidationFailedError
from app.db.models import AgentRun, AgentStep, Alert, Chunk, Document, Erasure, Job
from app.ingestion.pipeline import Ingestor
from app.llm.base import Message
from app.llm.fake import HashEmbedding, ScriptedChat
from app.packs.loader import load_pack
from app.privacy.masking import MaskedChat
from app.privacy.records import erase_document, purge_expired, search
from app.retrieval.answer import GroundedAnswerer
from app.retrieval.search import HybridSearcher
from tests.conftest import FIXTURE_PACKS_DIR
from tests.integration.test_security import bearer, secured

DUMMY = load_pack(FIXTURE_PACKS_DIR / "dummy")
LEA = b"# Visit\n\nLea Martin came on Monday. Call her on +33 6 12 34 56 78."
OTHER = b"# Garden\n\nWater the tomatoes every evening."
FIELDS = '{"topic": "home", "priority": 2}'


async def add(session: AsyncSession, name: str, content: bytes) -> Document:
    ingestor = Ingestor(session, embedder=HashEmbedding(1024), chat=ScriptedChat([FIELDS]))
    result = await ingestor.ingest(DUMMY, filename=name, content=content, document_type="note")
    return result.document


async def add_run(
    session: AsyncSession, *, output: dict[str, Any], status: str = "completed", days: int = 0
) -> uuid.UUID:
    run = AgentRun(pack="dummy", task="check", status=status, model="m")
    session.add(run)
    await session.flush()
    session.add(AgentStep(run_id=run.id, index=0, kind="tool", output=output))
    await session.execute(
        text(
            "INSERT INTO checkpoints"
            " (thread_id, checkpoint_ns, checkpoint_id, checkpoint, metadata)"
            " VALUES (:id, '', '1', '{}', '{}')"
        ),
        {"id": str(run.id)},
    )
    await session.commit()
    if days:
        await session.execute(
            update(AgentRun)
            .where(AgentRun.id == run.id)
            .values(updated_at=datetime.now(UTC) - timedelta(days=days))
        )
        await session.commit()
    return run.id


async def count(session: AsyncSession, model: Any) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


async def checkpoints(session: AsyncSession, run_id: uuid.UUID) -> int:
    return (
        await session.scalar(
            text("SELECT count(*) FROM checkpoints WHERE thread_id = :id"), {"id": str(run_id)}
        )
        or 0
    )


async def test_search_finds_a_person_however_the_number_is_written(
    db_session: AsyncSession,
) -> None:
    visit = await add(db_session, "visit.md", LEA)
    await add(db_session, "garden.md", OTHER)
    run_id = await add_run(db_session, output={"text": "call 0612345678"})
    for term in ("06 12 34 56 78", "+33612345678", "0033 6 12 34 56 78"):
        report = await search(db_session, "dummy", term)
        assert [d.id for d in report.documents] == [visit.id]
        assert report.documents[0].passages == 1
        assert report.run_ids == [run_id]
    assert [d.id for d in (await search(db_session, "dummy", "lea  MARTIN")).documents] == [
        visit.id
    ]
    assert (await search(db_session, "it-ops", "Lea Martin")).documents == []


async def test_erasure_removes_every_copy_and_nothing_else(db_session: AsyncSession) -> None:
    visit = await add(db_session, "visit.md", LEA)
    garden = await add(db_session, "garden.md", OTHER)
    by_id = await add_run(db_session, output={"document_id": str(visit.id)})
    by_name = await add_run(db_session, output={"source": "visit.md"}, status="awaiting_approval")
    unrelated = await add_run(db_session, output={"document_id": str(garden.id)})
    for document_id, run_id in ((visit.id, None), (None, by_id), (garden.id, None)):
        db_session.add(
            Alert(
                pack="dummy",
                severity="low",
                message="m",
                source="agent",
                document_id=document_id,
                run_id=run_id,
            )
        )
    for name in ("visit.md", "garden.md"):
        db_session.add(
            Job(
                pack="dummy",
                kind="ingest_document",
                source="webhook",
                dedup_key=name,
                payload_hash="h",
                payload={"filename": name},
                status="failed",
            )
        )
    await db_session.commit()

    record = await erase_document(db_session, "dummy", visit.id, requested_by="ana")

    assert record.erased == {
        "alerts": 2,
        "jobs": 1,
        "agent_runs": 2,
        "passages": 1,
        "documents": 1,
    }
    assert await count(db_session, Document) == 1
    assert await count(db_session, Alert) == 1
    assert await count(db_session, Job) == 1
    assert (await db_session.scalars(select(AgentRun.id))).all() == [unrelated]
    assert (await db_session.scalars(select(Chunk.document_id))).all() == [garden.id]
    assert await checkpoints(db_session, by_id) == await checkpoints(db_session, by_name) == 0
    assert await checkpoints(db_session, unrelated) == 1
    assert (await search(db_session, "dummy", "Lea Martin")).documents == []
    # The receipt itself must not name anyone.
    stored = await db_session.scalar(text("SELECT row_to_json(e)::text FROM erasures e"))
    assert "visit" not in stored
    assert "Lea" not in stored


async def test_an_erased_file_cannot_come_back(db_session: AsyncSession) -> None:
    visit = await add(db_session, "visit.md", LEA)
    await erase_document(db_session, "dummy", visit.id, requested_by="ana")
    with pytest.raises(ValidationFailedError, match="erased on request"):
        await add(db_session, "renamed.md", LEA)
    assert await count(db_session, Document) == 0


async def test_erasure_waits_for_a_run_that_is_reading(db_session: AsyncSession) -> None:
    visit = await add(db_session, "visit.md", LEA)
    document_id = visit.id
    await add_run(db_session, output={"document_id": str(document_id)}, status="running")
    with pytest.raises(ConflictError):
        await erase_document(db_session, "dummy", document_id, requested_by="ana")
    await db_session.rollback()
    assert await count(db_session, Document) == 1
    assert await count(db_session, Erasure) == 0


async def test_retention_deletes_only_finished_and_expired(db_session: AsyncSession) -> None:
    old = await add_run(db_session, output={}, days=40)
    recent = await add_run(db_session, output={}, days=10)
    waiting = await add_run(db_session, output={}, days=40, status="awaiting_approval")

    dry = await purge_expired(db_session, runs_days=30, jobs_days=30, dry_run=True)
    assert dry == {"agent_runs": 1, "jobs": 0}
    assert await count(db_session, AgentRun) == 3

    assert await purge_expired(db_session, runs_days=30, jobs_days=None) == dry
    assert set((await db_session.scalars(select(AgentRun.id))).all()) == {recent, waiting}
    assert await checkpoints(db_session, old) == 0
    assert await purge_expired(db_session, runs_days=None, jobs_days=None) == {
        "agent_runs": 0,
        "jobs": 0,
    }


async def test_citations_survive_masking(db_session: AsyncSession) -> None:
    """The model quotes a placeholder; the citation is verified against the real sentence."""
    await add(db_session, "visit.md", LEA)
    sent: list[str] = []

    def reply(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
        sent.extend(m.content for m in messages)
        quote = "Call her on [PHONE_1]."
        assert quote in messages[-1].content
        return json.dumps(
            {
                "answer": "Her number is [PHONE_1] [S1].",
                "found": True,
                "confidence": "high",
                "citations": [{"source": "S1", "quote": quote}],
            }
        )

    hits = await HybridSearcher(db_session, HashEmbedding(1024)).search(DUMMY, "Lea Martin number")
    answerer = GroundedAnswerer(MaskedChat(ScriptedChat(responder=reply)), pack_prompt="Notes.")
    answer = await answerer.answer("What is Lea Martin's number?", hits)
    assert answer.grounded
    assert answer.answer == "Her number is +33 6 12 34 56 78 [S1]."
    assert answer.citations[0].quote == "Call her on +33 6 12 34 56 78."
    assert not any("12 34 56 78" in s for s in sent)


async def test_api_needs_the_approver_role(postgres_url: str, db_session: AsyncSession) -> None:
    visit = await add(db_session, "visit.md", LEA)
    path = f"/packs/dummy/documents/{visit.id}/erasure"
    async with secured(postgres_url) as api:
        for role in ("viewer", "operator"):
            assert (await api.post(path, headers=bearer(role))).status_code == 403
            assert (await api.get("/packs/dummy/erasures", headers=bearer(role))).status_code == 403
            search_reply = await api.post(
                "/packs/dummy/privacy/search", headers=bearer(role), json={"term": "Lea"}
            )
            assert search_reply.status_code == 403
        found = await api.post(
            "/packs/dummy/privacy/search", headers=bearer("approver"), json={"term": "Lea Martin"}
        )
        assert [d["source_name"] for d in found.json()["documents"]] == ["visit.md"]
        receipt = (await api.post(path, headers=bearer("approver"))).json()
        assert receipt["requested_by"] == "approver"
        assert receipt["erased"]["documents"] == 1
        assert (await api.post(path, headers=bearer("approver"))).status_code == 404
        listed = (await api.get("/packs/dummy/erasures", headers=bearer("approver"))).json()
        assert listed == [receipt]
