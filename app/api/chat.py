import json
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Body
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import PackDep, ProvidersDep, RateLimited, SearcherDep, SettingsDep, Viewer
from app.core.config import Settings
from app.core.errors import AppError
from app.llm.base import Message
from app.retrieval.answer import GroundedAnswer, GroundedAnswerer
from app.retrieval.filters import SearchFilters
from app.retrieval.search import SearchMode

router = APIRouter(prefix="/packs/{pack}", tags=["chat"], dependencies=[Viewer])


class RetrievalOptions(BaseModel):
    filters: SearchFilters = Field(default_factory=SearchFilters)
    top_k: int | None = Field(default=None, ge=1, le=50)
    mode: SearchMode | None = None
    rerank: bool | None = None

    def resolved(self, settings: Settings) -> tuple[int, SearchMode, bool]:
        return (
            self.top_k or settings.retrieval_top_k,
            self.mode or settings.retrieval_mode,
            settings.rerank_enabled if self.rerank is None else self.rerank,
        )


class SearchRequest(RetrievalOptions):
    query: str = Field(min_length=1, max_length=2000)


class SearchResult(BaseModel):
    chunk_id: str
    document_id: str
    document_title: str
    source_name: str
    document_type: str
    page: int | None
    page_end: int | None
    section_path: list[str]
    text: str
    score: float
    vector_rank: int | None
    keyword_rank: int | None
    rerank_score: float | None


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(RetrievalOptions):
    question: str = Field(min_length=1, max_length=2000)
    history: list[Turn] = Field(default_factory=list, max_length=20)
    stream: bool = False


@router.post("/search")
async def search(
    pack: PackDep, searcher: SearcherDep, settings: SettingsDep, body: SearchRequest
) -> list[SearchResult]:
    top_k, mode, rerank = body.resolved(settings)
    hits = await searcher.search(
        pack, body.query, filters=body.filters, top_k=top_k, mode=mode, rerank=rerank
    )
    return [
        SearchResult(
            chunk_id=str(h.chunk_id),
            document_id=str(h.document_id),
            document_title=h.document_title,
            source_name=h.source_name,
            document_type=h.document_type,
            page=h.page,
            page_end=h.page_end,
            section_path=h.section_path,
            text=h.text,
            score=h.score,
            vector_rank=h.vector_rank,
            keyword_rank=h.keyword_rank,
            rerank_score=h.rerank_score,
        )
        for h in hits
    ]


@router.post("/chat", response_model=GroundedAnswer, dependencies=[RateLimited])
async def chat(
    pack: PackDep,
    searcher: SearcherDep,
    providers: ProvidersDep,
    settings: SettingsDep,
    body: Annotated[ChatRequest, Body()],
) -> GroundedAnswer | StreamingResponse:
    top_k, mode, rerank = body.resolved(settings)
    hits = await searcher.search(
        pack, body.question, filters=body.filters, top_k=top_k, mode=mode, rerank=rerank
    )
    answerer = GroundedAnswerer(providers.chat, pack_prompt=pack.prompts["system"])
    history = [Message(t.role, t.content) for t in body.history]
    if not body.stream:
        return await answerer.answer(body.question, hits, history)

    async def events() -> AsyncIterator[str]:
        try:
            async for event in answerer.stream(body.question, hits, history):
                yield _sse(event.event, event.data)
        except AppError as exc:
            yield _sse("error", {"code": exc.code, "message": exc.message})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
