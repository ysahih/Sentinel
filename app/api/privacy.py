"""Requests from the people documents are about. Every endpoint needs the approver role."""

import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import Approver, PackDep, PrincipalDep, SessionDep
from app.db.models import Erasure
from app.privacy import records

router = APIRouter(prefix="/packs/{pack}", tags=["privacy"], dependencies=[Approver])


class PersonSearch(BaseModel):
    # In the body, not the URL: identifiers must not end up in access logs.
    term: str = Field(min_length=3, max_length=200, description="A name or an identifier")


class DocumentHitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_name: str
    title: str | None
    passages: int


class SearchReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    documents: list[DocumentHitOut]
    run_ids: list[uuid.UUID]


class ErasureOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    pack: str
    document_id: uuid.UUID
    content_hash: str
    erased: dict[str, int]
    requested_by: str
    erased_at: datetime


@router.post("/privacy/search")
async def search_person(pack: PackDep, session: SessionDep, body: PersonSearch) -> SearchReportOut:
    return SearchReportOut.model_validate(await records.search(session, pack.name, body.term))


@router.post("/documents/{document_id}/erasure")
async def erase_document(
    pack: PackDep, session: SessionDep, principal: PrincipalDep, document_id: uuid.UUID
) -> ErasureOut:
    record = await records.erase_document(
        session, pack.name, document_id, requested_by=principal.name
    )
    return ErasureOut.model_validate(record)


@router.get("/erasures")
async def list_erasures(pack: PackDep, session: SessionDep) -> list[ErasureOut]:
    rows = await session.scalars(
        select(Erasure).where(Erasure.pack == pack.name).order_by(Erasure.erased_at.desc())
    )
    return [ErasureOut.model_validate(r) for r in rows]
