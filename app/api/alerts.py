import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.alerts import AlertStatus
from app.api.deps import Operator, PackDep, SessionDep, Viewer
from app.core.errors import NotFoundError
from app.db.models import Alert

router = APIRouter(tags=["alerts"], dependencies=[Viewer])


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    pack: str
    severity: str
    message: str
    source: str
    rule_id: str | None
    document_id: uuid.UUID | None
    run_id: uuid.UUID | None
    status: str
    created_at: datetime


class StatusUpdate(BaseModel):
    status: AlertStatus


@router.get("/packs/{pack}/alerts")
async def list_alerts(
    pack: PackDep,
    session: SessionDep,
    status: Annotated[AlertStatus | None, Query()] = None,
    document_id: Annotated[uuid.UUID | None, Query(description="Only this document's")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AlertOut]:
    query = (
        select(Alert).where(Alert.pack == pack.name).order_by(Alert.created_at.desc()).limit(limit)
    )
    if status:
        query = query.where(Alert.status == status)
    if document_id:
        query = query.where(Alert.document_id == document_id)
    return [AlertOut.model_validate(a) for a in await session.scalars(query)]


@router.patch("/alerts/{alert_id}", dependencies=[Operator])
async def update_alert(alert_id: uuid.UUID, body: StatusUpdate, session: SessionDep) -> AlertOut:
    alert = await session.get(Alert, alert_id)
    if alert is None:
        raise NotFoundError(f"alert {alert_id} not found")
    alert.status = body.status
    await session.commit()
    return AlertOut.model_validate(alert)
