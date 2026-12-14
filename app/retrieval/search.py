import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal, Protocol

from sqlalchemy import ColumnElement, case, func, literal, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProviderUnavailableError
from app.db.models import Chunk, Document
from app.llm.base import EmbeddingModel, LLMError
from app.retrieval.filters import SearchFilters

if TYPE_CHECKING:
    from app.packs.loader import Pack

SearchMode = Literal["hybrid", "vector", "keyword"]
RRF_K = 60
_TERM = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True)
class SearchHit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    source_name: str
    document_type: str
    page: int | None
    page_end: int | None
    section_path: list[str]
    text: str
    score: float
    vector_rank: int | None = None
    keyword_rank: int | None = None
    rerank_score: float | None = None


class Reranker(Protocol):
    name: str

    async def score(self, query: str, passages: Sequence[str]) -> list[float]: ...


def keyword_query_terms(query: str, limit: int = 32) -> list[str]:
    seen: dict[str, None] = {}
    for term in _TERM.findall(query.lower()):
        if len(term) > 1:
            seen.setdefault(term, None)
    return list(seen)[:limit]


class HybridSearcher:
    def __init__(
        self,
        session: AsyncSession,
        embedder: EmbeddingModel,
        *,
        reranker: Reranker | None = None,
        candidates: int = 40,
    ) -> None:
        self._session = session
        self._embedder = embedder
        self._reranker = reranker
        self._candidates = candidates

    async def search(
        self,
        pack: "Pack",
        query: str,
        *,
        filters: SearchFilters | None = None,
        top_k: int = 6,
        mode: SearchMode = "hybrid",
        rerank: bool = False,
    ) -> list[SearchHit]:
        filters = filters or SearchFilters()
        filters.validate_for(pack)
        scope = [Chunk.pack == pack.name, *filters.clauses()]

        vector_ranks: dict[uuid.UUID, int] = {}
        keyword_ranks: dict[uuid.UUID, int] = {}
        if mode in ("hybrid", "vector"):
            vector_ranks = await self._vector_candidates(query, scope)
        if mode in ("hybrid", "keyword"):
            keyword_ranks = await self._keyword_candidates(query, scope)

        fused: dict[uuid.UUID, float] = {}
        for ranks in (vector_ranks, keyword_ranks):
            for chunk_id, rank in ranks.items():
                fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)
        ordered = sorted(fused, key=lambda cid: fused[cid], reverse=True)

        use_rerank = rerank and self._reranker is not None
        pool = ordered[: max(top_k * 3, 20)] if use_rerank else ordered[:top_k]
        hits = await self._load_hits(pool, fused, vector_ranks, keyword_ranks)
        if use_rerank and self._reranker is not None and hits:
            scores = await self._reranker.score(query, [h.text for h in hits])
            hits = [
                replace(h, rerank_score=s, score=s)
                for h, s in sorted(zip(hits, scores, strict=True), key=lambda p: -p[1])
            ]
        return hits[:top_k]

    async def _vector_candidates(
        self, query: str, scope: list[ColumnElement[bool]]
    ) -> dict[uuid.UUID, int]:
        try:
            (vector,) = await self._embedder.embed([query], query=True)
        except LLMError as exc:
            raise ProviderUnavailableError(f"embedding provider failed: {exc}") from exc
        distance = Chunk.embedding.cosine_distance(vector)
        await self._session.execute(text("SET LOCAL hnsw.ef_search = 100"))
        await self._session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        rows = await self._session.execute(
            select(Chunk.id)
            .join(Document, Document.id == Chunk.document_id)
            .where(*scope)
            .order_by(distance)
            .limit(self._candidates)
        )
        return {row[0]: rank for rank, row in enumerate(rows, start=1)}

    async def _keyword_candidates(
        self, query: str, scope: list[ColumnElement[bool]]
    ) -> dict[uuid.UUID, int]:
        """Lexical ranking: sum over query terms of IDF x (1 + ts_rank), BM25-style.

        PostgreSQL's ts_rank has no corpus statistics, so frequent terms dominate; document
        frequencies are computed per query over the pack's chunks to weight rare terms.
        """
        terms = keyword_query_terms(query)
        if not terms:
            return {}
        queries = [
            func.to_tsquery("sentinel_fr", t).op("||")(func.to_tsquery("sentinel_en", t))
            for t in terms
        ]
        pack_scope = scope[0]
        counts = (
            await self._session.execute(
                select(
                    func.count(),
                    *[func.count().filter(Chunk.tsv.op("@@")(q)) for q in queries],
                ).where(pack_scope)
            )
        ).one()
        total, frequencies = counts[0], counts[1:]
        weighted = [
            (q, math.log((total - df + 0.5) / (df + 0.5) + 1.0))
            for q, df in zip(queries, frequencies, strict=True)
            if df > 0
        ]
        if not weighted:
            return {}
        score = sum(
            (
                case((Chunk.tsv.op("@@")(q), idf * (1.0 + func.ts_rank(Chunk.tsv, q))), else_=0.0)
                for q, idf in weighted
            ),
            start=literal(0.0),
        )
        any_term = or_(*[Chunk.tsv.op("@@")(q) for q, _ in weighted])
        rows = await self._session.execute(
            select(Chunk.id)
            .join(Document, Document.id == Chunk.document_id)
            .where(*scope, any_term)
            .order_by(score.desc(), Chunk.id)
            .limit(self._candidates)
        )
        return {row[0]: r for r, row in enumerate(rows, start=1)}

    async def _load_hits(
        self,
        chunk_ids: list[uuid.UUID],
        fused: dict[uuid.UUID, float],
        vector_ranks: dict[uuid.UUID, int],
        keyword_ranks: dict[uuid.UUID, int],
    ) -> list[SearchHit]:
        if not chunk_ids:
            return []
        rows = await self._session.execute(
            select(Chunk, Document.title, Document.source_name, Document.document_type)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.id.in_(chunk_ids))
        )
        by_id = {
            chunk.id: SearchHit(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_title=title or source_name,
                source_name=source_name,
                document_type=document_type,
                page=chunk.page,
                page_end=chunk.page_end,
                section_path=list(chunk.section_path),
                text=chunk.text,
                score=fused[chunk.id],
                vector_rank=vector_ranks.get(chunk.id),
                keyword_rank=keyword_ranks.get(chunk.id),
            )
            for chunk, title, source_name, document_type in rows
        }
        return [by_id[cid] for cid in chunk_ids if cid in by_id]
