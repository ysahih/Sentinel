import hashlib
import logging
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProviderUnavailableError, ValidationFailedError
from app.db.models import Chunk as ChunkRow
from app.db.models import Document, DocumentFile, Erasure
from app.ingestion.chunking import Chunk, chunk_document
from app.ingestion.extraction import extract_fields
from app.ingestion.loaders import LoadedDocument, load_document
from app.llm.base import ChatModel, EmbeddingModel, LLMError
from app.packs.loader import Pack

logger = logging.getLogger(__name__)

Outcome = Literal["created", "updated", "unchanged"]
EMBED_BATCH = 16


@dataclass(frozen=True)
class IngestResult:
    document: Document
    outcome: Outcome


class Ingestor:
    def __init__(
        self,
        session: AsyncSession,
        *,
        embedder: EmbeddingModel,
        chat: ChatModel,
        chunk_max_tokens: int = 350,
        chunk_overlap_ratio: float = 0.12,
    ) -> None:
        self._session = session
        self._embedder = embedder
        self._chat = chat
        self._chunk_max_tokens = chunk_max_tokens
        self._chunk_overlap_ratio = chunk_overlap_ratio

    @property
    def session(self) -> AsyncSession:
        return self._session

    async def ingest(
        self,
        pack: Pack,
        *,
        filename: str,
        content: bytes,
        document_type: str,
        force: bool = False,
    ) -> IngestResult:
        declared = {t.name for t in pack.manifest.document_types}
        if document_type not in declared:
            raise ValidationFailedError(
                f"document_type {document_type!r} is not declared by pack {pack.name!r}; "
                f"expected one of {sorted(declared)}"
            )
        content_hash = hashlib.sha256(content).hexdigest()
        if await self._session.scalar(
            select(Erasure.id).where(
                Erasure.pack == pack.name, Erasure.content_hash == content_hash
            )
        ):
            raise ValidationFailedError("this file was erased on request and cannot be added again")
        existing = await self._session.scalar(
            select(Document).where(Document.pack == pack.name, Document.source_name == filename)
        )
        if (
            not force
            and existing is not None
            and existing.content_hash == content_hash
            and existing.document_type == document_type
            and existing.embedding_model == self._embedder.name
        ):
            return IngestResult(existing, "unchanged")

        started = time.perf_counter()
        loaded = load_document(filename, content)
        chunks = chunk_document(
            loaded, max_tokens=self._chunk_max_tokens, overlap_ratio=self._chunk_overlap_ratio
        )
        vectors = await self._embed(loaded.title, chunks)
        extraction_status, extracted, extraction_error = await self._extract(
            pack, document_type, loaded
        )

        document = existing or Document(id=uuid.uuid4(), pack=pack.name, source_name=filename)
        document.title = loaded.title or filename
        document.document_type = document_type
        document.format = loaded.format
        document.content_hash = content_hash
        document.size_bytes = len(content)
        document.language = _majority_language(chunks)
        document.page_count = loaded.page_count
        document.chunk_count = len(chunks)
        document.embedding_model = self._embedder.name
        document.extraction_status = extraction_status
        document.extracted = extracted
        document.extraction_error = extraction_error

        if existing is None:
            self._session.add(document)
            await self._session.flush()
        else:
            await self._session.execute(delete(ChunkRow).where(ChunkRow.document_id == document.id))
        await self._session.merge(DocumentFile(document_id=document.id, content=content))
        self._session.add_all(
            ChunkRow(
                document_id=document.id,
                pack=pack.name,
                chunk_index=chunk.index,
                page=chunk.page,
                page_end=chunk.page_end,
                section_path=chunk.section_path,
                text=chunk.text,
                context=chunk.context(document.title),
                token_count=chunk.token_count,
                language=chunk.language,
                embedding=vector,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        )
        await self._session.commit()
        await self._session.refresh(document)

        outcome: Outcome = "created" if existing is None else "updated"
        logger.info(
            "document ingested",
            extra={
                "pack": pack.name,
                "document_id": str(document.id),
                "outcome": outcome,
                "chunks": len(chunks),
                "extraction": extraction_status,
                "duration_ms": round((time.perf_counter() - started) * 1000),
            },
        )
        return IngestResult(document, outcome)

    async def _embed(self, title: str | None, chunks: list[Chunk]) -> list[list[float]]:
        inputs = [c.embedding_input(title) for c in chunks]
        vectors: list[list[float]] = []
        try:
            for start in range(0, len(inputs), EMBED_BATCH):
                vectors.extend(await self._embedder.embed(inputs[start : start + EMBED_BATCH]))
        except LLMError as exc:
            raise ProviderUnavailableError(f"embedding provider failed: {exc}") from exc
        return vectors

    async def _extract(
        self, pack: Pack, document_type: str, loaded: LoadedDocument
    ) -> tuple[str, dict[str, object] | None, str | None]:
        config = pack.manifest.extraction
        model = pack.extraction_model
        if config is None or model is None or document_type not in config.applies_to:
            return "not_applicable", None, None
        result = await extract_fields(
            self._chat,
            model,
            document_text=loaded.text,
            instructions=pack.prompts.get("extraction"),
        )
        return result.status, result.data, result.error

    async def delete(self, pack: Pack, document_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            delete(Document).where(Document.pack == pack.name, Document.id == document_id)
        )
        await self._session.commit()
        return bool(result.rowcount)  # type: ignore[attr-defined]


def _majority_language(chunks: list[Chunk]) -> str:
    weights: Counter[str] = Counter()
    for chunk in chunks:
        weights[chunk.language] += chunk.token_count
    return weights.most_common(1)[0][0] if weights else "en"
