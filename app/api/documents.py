import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.api.deps import (
    IngestorDep,
    Operator,
    PackDep,
    RateLimited,
    SessionDep,
    SettingsDep,
    Viewer,
)
from app.core.errors import NotFoundError, PayloadTooLargeError
from app.db.models import Document
from app.processing import process_document

router = APIRouter(prefix="/packs/{pack}/documents", tags=["documents"], dependencies=[Viewer])
_READ_CHUNK = 1024 * 1024


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    pack: str
    source_name: str
    title: str | None
    document_type: str
    format: str
    language: str
    page_count: int | None
    chunk_count: int
    size_bytes: int
    content_hash: str
    extraction_status: str
    extraction_error: str | None
    extracted: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class UploadResult(BaseModel):
    outcome: Literal["created", "updated", "unchanged"]
    document: DocumentOut
    alert_ids: list[uuid.UUID] = []


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    data = bytearray()
    while chunk := await upload.read(_READ_CHUNK):
        data += chunk
        if len(data) > limit:
            raise PayloadTooLargeError(f"file exceeds the {limit // (1024 * 1024)} MB limit")
    return bytes(data)


@router.post("", dependencies=[Operator, RateLimited])
async def upload_document(
    pack: PackDep,
    ingestor: IngestorDep,
    settings: SettingsDep,
    response: Response,
    file: Annotated[UploadFile, File()],
    document_type: Annotated[str, Form()],
) -> UploadResult:
    content = await _read_limited(file, int(settings.max_upload_mb * 1024 * 1024))
    filename = (file.filename or "upload").rsplit("/", 1)[-1][:255]
    processed = await process_document(
        ingestor, pack, filename=filename, content=content, document_type=document_type
    )
    result = processed.ingest
    if result.outcome == "created":
        response.status_code = status.HTTP_201_CREATED
    return UploadResult(
        outcome=result.outcome,
        document=DocumentOut.model_validate(result.document),
        alert_ids=[a.id for a in processed.alerts],
    )


@router.get("")
async def list_documents(
    pack: PackDep,
    session: SessionDep,
    document_type: Annotated[str | None, Query()] = None,
) -> list[DocumentOut]:
    query = select(Document).where(Document.pack == pack.name).order_by(Document.source_name)
    if document_type:
        query = query.where(Document.document_type == document_type)
    return [DocumentOut.model_validate(d) for d in await session.scalars(query)]


@router.get("/{document_id}")
async def get_document(pack: PackDep, session: SessionDep, document_id: uuid.UUID) -> DocumentOut:
    document = await session.scalar(
        select(Document).where(Document.pack == pack.name, Document.id == document_id)
    )
    if document is None:
        raise NotFoundError(f"document {document_id} not found in pack {pack.name!r}")
    return DocumentOut.model_validate(document)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Operator])
async def delete_document(pack: PackDep, ingestor: IngestorDep, document_id: uuid.UUID) -> None:
    if not await ingestor.delete(pack, document_id):
        raise NotFoundError(f"document {document_id} not found in pack {pack.name!r}")
