"""How a pack is doing: agent outcomes, human reviews, alerts and documents over a period."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import PackDep, SessionDep, Viewer
from app.db.models import AgentRun, AgentStep, Alert, Document

router = APIRouter(tags=["insights"], dependencies=[Viewer])


class AgentInsights(BaseModel):
    runs: int
    completed: int
    failed: int
    awaiting_approval: int
    grounded: int
    median_model_ms: int | None
    tokens: int


class ReviewInsights(BaseModel):
    approved: int
    rejected: int


class AlertInsights(BaseModel):
    raised: int
    resolved: int
    open_by_severity: dict[str, int]


class DocumentInsights(BaseModel):
    total: int
    added: int
    extraction_failed: int


class DayInsights(BaseModel):
    day: date
    completed: int
    failed: int
    unfinished: int


class Insights(BaseModel):
    days: int
    agent: AgentInsights
    reviews: ReviewInsights
    alerts: AlertInsights
    documents: DocumentInsights
    daily: list[DayInsights]


@router.get("/packs/{pack}/insights")
async def get_insights(
    pack: PackDep,
    session: SessionDep,
    days: Annotated[int, Query(ge=1, le=90, description="Calendar days (UTC), today included")] = 7,
) -> Insights:
    """Counts only: no task, answer or document text leaves through this endpoint."""
    first = datetime.now(UTC).date() - timedelta(days=days - 1)
    since = datetime.combine(first, time.min, tzinfo=UTC)
    return Insights(
        days=days,
        agent=await _agent(session, pack.name, since),
        reviews=await _reviews(session, pack.name, since),
        alerts=await _alerts(session, pack.name, since),
        documents=await _documents(session, pack.name, since),
        daily=await _daily(session, pack.name, since, [first + timedelta(n) for n in range(days)]),
    )


async def _agent(session: AsyncSession, pack: str, since: datetime) -> AgentInsights:
    done = AgentRun.status == "completed"
    row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(done),
                func.count().filter(AgentRun.status == "failed"),
                func.count().filter(AgentRun.status == "awaiting_approval"),
                func.count().filter(done, AgentRun.final["grounded"].as_boolean()),
                func.percentile_cont(0.5).within_group(AgentRun.llm_latency_ms).filter(done),
                func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0),
            ).where(AgentRun.pack == pack, AgentRun.created_at >= since)
        )
    ).one()
    runs, completed, failed, awaiting, grounded, median, tokens = row
    return AgentInsights(
        runs=runs,
        completed=completed,
        failed=failed,
        awaiting_approval=awaiting,
        grounded=grounded,
        median_model_ms=None if median is None else round(median),
        tokens=tokens,
    )


async def _reviews(session: AsyncSession, pack: str, since: datetime) -> ReviewInsights:
    approved = AgentStep.input["approved"].as_boolean()
    row = (
        await session.execute(
            select(func.count().filter(approved), func.count().filter(~approved))
            .join(AgentRun, AgentStep.run_id == AgentRun.id)
            .where(
                AgentRun.pack == pack, AgentStep.kind == "approval", AgentStep.created_at >= since
            )
        )
    ).one()
    return ReviewInsights(approved=row[0], rejected=row[1])


async def _alerts(session: AsyncSession, pack: str, since: datetime) -> AlertInsights:
    raised, resolved = (
        await session.execute(
            select(func.count(), func.count().filter(Alert.status == "resolved")).where(
                Alert.pack == pack, Alert.created_at >= since
            )
        )
    ).one()
    # Open alerts are counted whatever their age: an old one still needs someone.
    still_open = await session.execute(
        select(Alert.severity, func.count())
        .where(Alert.pack == pack, Alert.status == "open")
        .group_by(Alert.severity)
    )
    return AlertInsights(
        raised=raised,
        resolved=resolved,
        open_by_severity={severity: count for severity, count in still_open},
    )


async def _documents(session: AsyncSession, pack: str, since: datetime) -> DocumentInsights:
    total, added, failed = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(Document.created_at >= since),
                func.count().filter(Document.extraction_status == "failed"),
            ).where(Document.pack == pack)
        )
    ).one()
    return DocumentInsights(total=total, added=added, extraction_failed=failed)


async def _daily(
    session: AsyncSession, pack: str, since: datetime, days: list[date]
) -> list[DayInsights]:
    day = cast(func.timezone("UTC", AgentRun.created_at), Date)
    done, failed = AgentRun.status == "completed", AgentRun.status == "failed"
    rows = await session.execute(
        select(
            day,
            func.count().filter(done),
            func.count().filter(failed),
            func.count().filter(~done, ~failed),
        )
        .where(AgentRun.pack == pack, AgentRun.created_at >= since)
        .group_by(day)
    )
    counts = {row[0]: row[1:] for row in rows}
    return [
        DayInsights(day=d, completed=c, failed=f, unfinished=u)
        for d in days
        for c, f, u in [counts.get(d, (0, 0, 0))]
    ]
