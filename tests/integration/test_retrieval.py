from collections.abc import Sequence

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document
from app.ingestion.pipeline import Ingestor
from app.llm.fake import HashEmbedding, ScriptedChat
from app.packs.loader import load_pack
from app.retrieval.filters import Range, SearchFilters
from app.retrieval.search import HybridSearcher
from tests.conftest import FIXTURE_PACKS_DIR, PACKS_DIR

DUMMY = load_pack(FIXTURE_PACKS_DIR / "dummy")
IT_OPS = load_pack(PACKS_DIR / "it_ops")

NOTES = {
    "budget.md": ("# Budget\n\nThe error budget for the gateway is 21.6 minutes.", "money", 1),
    "gateway.md": (
        "# Gateway\n\nThe gateway gateway gateway handles payments for the gateway.",
        "tech",
        2,
    ),
    "echeance.md": ("# Échéances\n\nLes échéances des actions correctives sont fixées.", "tech", 5),
}


@pytest.fixture
async def seeded(db_session: AsyncSession) -> AsyncSession:
    for name, (body, topic, priority) in NOTES.items():
        chat = ScriptedChat([f'{{"topic": "{topic}", "priority": {priority}}}'])
        ingestor = Ingestor(db_session, embedder=HashEmbedding(1024), chat=chat)
        await ingestor.ingest(DUMMY, filename=name, content=body.encode(), document_type="note")
    runbook = PACKS_DIR / "it_ops/data/runbook/RB-001-pgw-db-pool-exhaustion.md"
    await Ingestor(db_session, embedder=HashEmbedding(1024), chat=ScriptedChat()).ingest(
        IT_OPS, filename=runbook.name, content=runbook.read_bytes(), document_type="runbook"
    )
    return db_session


def _searcher(session: AsyncSession, **kwargs: object) -> HybridSearcher:
    return HybridSearcher(session, HashEmbedding(1024), **kwargs)  # type: ignore[arg-type]


async def test_keyword_ranking_weights_rare_terms(seeded: AsyncSession) -> None:
    hits = await _searcher(seeded).search(DUMMY, "error budget gateway", mode="keyword", top_k=3)
    assert [h.source_name for h in hits][:2] == ["budget.md", "gateway.md"]
    assert hits[0].keyword_rank == 1
    assert hits[0].vector_rank is None


async def test_french_keyword_search_ignores_accents(seeded: AsyncSession) -> None:
    hits = await _searcher(seeded).search(DUMMY, "echeance corrective", mode="keyword")
    assert [h.source_name for h in hits] == ["echeance.md"]


async def test_vector_and_hybrid_modes(seeded: AsyncSession) -> None:
    vector = await _searcher(seeded).search(DUMMY, "error budget minutes", mode="vector", top_k=3)
    assert vector[0].source_name == "budget.md"
    assert vector[0].vector_rank == 1
    hybrid = await _searcher(seeded).search(DUMMY, "error budget minutes", top_k=3)
    assert hybrid[0].source_name == "budget.md"
    assert hybrid[0].vector_rank == 1
    assert hybrid[0].keyword_rank == 1
    assert hybrid[0].section_path == ["Budget"]


async def test_stopword_only_query_has_no_keyword_hits(seeded: AsyncSession) -> None:
    assert await _searcher(seeded).search(DUMMY, "the and of", mode="keyword") == []
    assert await _searcher(seeded).search(DUMMY, "?", mode="keyword") == []


async def test_search_is_scoped_to_pack(seeded: AsyncSession) -> None:
    hits = await _searcher(seeded).search(IT_OPS, "gateway budget", top_k=10)
    assert {h.source_name for h in hits} == {"RB-001-pgw-db-pool-exhaustion.md"}


async def test_field_and_type_filters(seeded: AsyncSession) -> None:
    searcher = _searcher(seeded)
    hits = await searcher.search(
        DUMMY, "gateway budget échéances", filters=SearchFilters(fields={"topic": "tech"})
    )
    assert {h.source_name for h in hits} == {"gateway.md", "echeance.md"}
    hits = await searcher.search(
        DUMMY, "gateway budget", filters=SearchFilters(fields={"topic": ["money", "none"]})
    )
    assert {h.source_name for h in hits} == {"budget.md"}
    hits = await searcher.search(
        DUMMY, "gateway", filters=SearchFilters(document_types=["note"]), mode="vector", top_k=10
    )
    assert len(hits) == 3


async def test_range_filter_on_extracted_number(seeded: AsyncSession) -> None:
    clauses = SearchFilters(fields={"priority": Range(gte=2, lte=4)}).clauses()
    names = await seeded.scalars(select(Document.source_name).where(*clauses))
    assert list(names) == ["gateway.md"]


async def test_rerank_reorders_hits(seeded: AsyncSession) -> None:
    class LengthReranker:
        name = "fake/length"

        async def score(self, query: str, passages: Sequence[str]) -> list[float]:
            return [-float(len(p)) for p in passages]

    searcher = _searcher(seeded, reranker=LengthReranker())
    hits = await searcher.search(DUMMY, "gateway budget échéances", top_k=3, rerank=True)
    assert [h.rerank_score for h in hits] == sorted((h.rerank_score for h in hits), reverse=True)
    assert all(h.score == h.rerank_score for h in hits)


async def test_search_and_chat_api(api: AsyncClient) -> None:
    body = "# Budget\n\nThe error budget for the gateway is 21.6 minutes per 30 days."
    resp = await api.post(
        "/packs/dummy/documents",
        files={"file": ("budget.md", body.encode(), "text/markdown")},
        data={"document_type": "note"},
    )
    assert resp.status_code == 201

    hits = (await api.post("/packs/dummy/search", json={"query": "error budget"})).json()
    assert hits[0]["source_name"] == "budget.md"
    assert hits[0]["section_path"] == ["Budget"]

    answer = (await api.post("/packs/dummy/chat", json={"question": "What is the budget?"})).json()
    assert answer["found"] is True
    assert answer["grounded"] is True
    assert answer["citations"][0]["source_name"] == "budget.md"
    assert answer["citations"][0]["quote"] in body

    resp = await api.post(
        "/packs/dummy/chat", json={"question": "What is the budget?", "stream": True}
    )
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = [line.split(": ", 1)[1] for line in resp.text.splitlines() if line.startswith("event")]
    assert events[0] == "sources"
    assert events[-1] == "answer"
    assert "token" in events

    bad = await api.post(
        "/packs/dummy/search", json={"query": "x", "filters": {"fields": {"nope": 1}}}
    )
    assert bad.status_code == 422
