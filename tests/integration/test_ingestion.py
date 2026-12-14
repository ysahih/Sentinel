import asyncio
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProviderUnavailableError, ValidationFailedError
from app.db.models import Chunk, Document, DocumentFile
from app.ingestion.pipeline import Ingestor
from app.llm.base import ProviderError
from app.llm.fake import HashEmbedding, ScriptedChat
from app.packs.loader import Pack, load_pack
from tests.conftest import FIXTURE_PACKS_DIR, PACKS_DIR
from tests.fakes import extraction_responder

IT_OPS = load_pack(PACKS_DIR / "it_ops")
QHSE = load_pack(PACKS_DIR / "qhse")
DUMMY = load_pack(FIXTURE_PACKS_DIR / "dummy")
PM_034 = PACKS_DIR / "it_ops/data/postmortem/PM-2026-034-pgw-pool-config.pdf"


def _ingestor(session: AsyncSession, chat: ScriptedChat | None = None) -> Ingestor:
    return Ingestor(
        session,
        embedder=HashEmbedding(1024),
        chat=chat or ScriptedChat(responder=extraction_responder),
    )


async def _chunk_ids(session: AsyncSession, document: Document) -> set[str]:
    rows = await session.scalars(select(Chunk.id).where(Chunk.document_id == document.id))
    return {str(r) for r in rows}


async def test_ingest_pdf_with_extraction(db_session: AsyncSession) -> None:
    result = await _ingestor(db_session).ingest(
        IT_OPS, filename=PM_034.name, content=PM_034.read_bytes(), document_type="postmortem"
    )
    doc = result.document
    assert result.outcome == "created"
    assert (doc.pack, doc.format, doc.page_count, doc.language) == ("it-ops", "pdf", 3, "en")
    assert doc.extraction_status == "ok"
    assert doc.extracted is not None
    assert doc.extracted["severity"] == "SEV2"
    chunks = (
        await db_session.scalars(
            select(Chunk).where(Chunk.document_id == doc.id).order_by(Chunk.chunk_index)
        )
    ).all()
    assert len(chunks) == doc.chunk_count > 3
    assert chunks[0].section_path[0].startswith("Postmortem PM-2026-034")
    assert any(c.page == 3 and "Root cause" in c.section_path for c in chunks)
    assert len(chunks[0].embedding) == 1024
    stored = await db_session.get(DocumentFile, doc.id)
    assert stored is not None
    assert stored.content == PM_034.read_bytes()


async def test_extraction_skipped_for_other_document_types(db_session: AsyncSession) -> None:
    path = PACKS_DIR / "it_ops/data/runbook/RB-001-pgw-db-pool-exhaustion.md"
    result = await _ingestor(db_session).ingest(
        IT_OPS, filename=path.name, content=path.read_bytes(), document_type="runbook"
    )
    assert result.document.extraction_status == "not_applicable"
    assert result.document.extracted is None


async def test_reingest_same_content_is_noop(db_session: AsyncSession) -> None:
    ingestor = _ingestor(db_session)
    first = await ingestor.ingest(DUMMY, filename="n.md", content=b"# A\n\nx", document_type="note")
    ids = await _chunk_ids(db_session, first.document)
    again = await ingestor.ingest(DUMMY, filename="n.md", content=b"# A\n\nx", document_type="note")
    assert again.outcome == "unchanged"
    assert again.document.id == first.document.id
    assert await _chunk_ids(db_session, again.document) == ids


async def test_changed_file_reindexes_only_that_document(db_session: AsyncSession) -> None:
    ingestor = _ingestor(db_session)
    other = await ingestor.ingest(
        DUMMY, filename="o.md", content=b"# O\n\nother", document_type="note"
    )
    other_ids = await _chunk_ids(db_session, other.document)
    first = await ingestor.ingest(
        DUMMY, filename="n.md", content=b"# A\n\nold", document_type="note"
    )
    old_ids = await _chunk_ids(db_session, first.document)

    updated = await ingestor.ingest(
        DUMMY, filename="n.md", content=b"# A\n\nnew text\n\n# B\n\nmore", document_type="note"
    )
    assert updated.outcome == "updated"
    assert updated.document.id == first.document.id
    new_ids = await _chunk_ids(db_session, updated.document)
    assert len(new_ids) == 2
    assert not new_ids & old_ids
    assert await _chunk_ids(db_session, other.document) == other_ids
    texts = await db_session.scalars(
        select(Chunk.text).where(Chunk.document_id == first.document.id)
    )
    assert sorted(texts) == ["more", "new text"]


async def test_unknown_document_type_rejected(db_session: AsyncSession) -> None:
    with pytest.raises(ValidationFailedError, match="not declared"):
        await _ingestor(db_session).ingest(
            DUMMY, filename="n.md", content=b"x", document_type="memo"
        )


async def test_failed_extraction_is_recorded_not_fatal(db_session: AsyncSession) -> None:
    chat = ScriptedChat(["{}"] * 3)
    result = await _ingestor(db_session, chat).ingest(
        DUMMY, filename="n.md", content=b"# T\n\nbody", document_type="note"
    )
    assert result.document.extraction_status == "failed"
    assert "topic" in (result.document.extraction_error or "")
    assert result.document.chunk_count == 1


async def test_embedding_failure_stores_nothing(db_session: AsyncSession) -> None:
    class DownEmbedder(HashEmbedding):
        async def embed(self, texts: object) -> list[list[float]]:  # type: ignore[override]
            raise ProviderError("down")

    ingestor = Ingestor(db_session, embedder=DownEmbedder(1024), chat=ScriptedChat())
    with pytest.raises(ProviderUnavailableError):
        await ingestor.ingest(DUMMY, filename="n.md", content=b"# T\n\nbody", document_type="note")
    await db_session.rollback()
    assert await db_session.scalar(select(func.count()).select_from(Document)) == 0


async def test_delete_cascades(db_session: AsyncSession) -> None:
    ingestor = _ingestor(db_session)
    result = await ingestor.ingest(
        DUMMY, filename="n.md", content=b"# T\n\nbody", document_type="note"
    )
    assert await ingestor.delete(DUMMY, result.document.id)
    assert not await ingestor.delete(DUMMY, result.document.id)
    assert await db_session.scalar(select(func.count()).select_from(Chunk)) == 0
    assert await db_session.scalar(select(func.count()).select_from(DocumentFile)) == 0


@pytest.mark.parametrize("pack", [IT_OPS, QHSE], ids=lambda p: p.name)
async def test_all_sample_documents_ingest(db_session: AsyncSession, pack: Pack) -> None:
    ingestor = _ingestor(db_session)
    paths: list[Path] = sorted(pack.data_dir.glob("*/*"))
    results = [
        await ingestor.ingest(
            pack, filename=p.name, content=p.read_bytes(), document_type=p.parent.name
        )
        for p in paths
    ]
    assert len(results) == len(paths) >= 15
    assert all(r.outcome == "created" and r.document.chunk_count > 0 for r in results)
    extracted = [r for r in results if r.document.extraction_status == "ok"]
    assert len(extracted) == 6
    assert {r.document.language for r in results} == {"en", "fr"}
    await asyncio.sleep(0)


class OtherEmbedding(HashEmbedding):
    """Same vectors, different model name: stands in for switching embedding models."""

    def __init__(self, dimension: int) -> None:
        super().__init__(dimension)
        self.name = "fake/other"


async def test_switching_embedding_model_reindexes_and_mixed_index_is_refused(
    db_session: AsyncSession, postgres_url: str
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.runtime import IndexMismatchError, check_index

    note = b"# Garden\n\nWater the tomatoes."
    first = await _ingestor(db_session).ingest(
        DUMMY, filename="g.md", content=note, document_type="note"
    )
    assert first.document.embedding_model == "fake/hash"
    chat = ScriptedChat(['{"topic": "garden", "priority": 1}'])
    switched = Ingestor(db_session, embedder=OtherEmbedding(1024), chat=chat)
    again = await switched.ingest(DUMMY, filename="g.md", content=note, document_type="note")
    assert again.outcome == "updated"
    assert again.document.embedding_model == "fake/other"

    engine = create_async_engine(postgres_url)
    sessionmaker = async_sessionmaker(engine)
    await check_index(sessionmaker, "fake/other")
    with pytest.raises(
        IndexMismatchError, match="indexed with fake/other but this process embeds with fake/hash"
    ):
        await check_index(sessionmaker, "fake/hash")
    await engine.dispose()
