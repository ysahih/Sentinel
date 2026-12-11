"""Read models for agent runs, shared by the REST API and the MCP server."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import NotFoundError
from app.db.models import AgentRun


class StepOut(BaseModel):
    index: int
    kind: str
    name: str | None
    input: Any
    output: Any
    error: str | None
    input_tokens: int
    output_tokens: int
    latency_ms: int
    created_at: datetime


class Usage(BaseModel):
    steps: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    llm_latency_ms: int
    duration_ms: int
    cost_usd: float = Field(description="Always 0: only local models and free tiers are supported")


class RunSummary(BaseModel):
    id: uuid.UUID
    pack: str
    task: str
    status: str
    model: str
    created_at: datetime
    updated_at: datetime


class RunDetail(RunSummary):
    final: dict[str, Any] | None
    pending_action: dict[str, Any] | None
    error: str | None
    usage: Usage
    steps: list[StepOut]


def run_detail(run: AgentRun) -> RunDetail:
    return RunDetail(
        id=run.id,
        pack=run.pack,
        task=run.task,
        status=run.status,
        model=run.model,
        created_at=run.created_at,
        updated_at=run.updated_at,
        final=run.final,
        pending_action=run.pending_action,
        error=run.error,
        usage=Usage(
            steps=run.step_count,
            tool_calls=sum(1 for s in run.steps if s.kind == "tool"),
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            llm_latency_ms=run.llm_latency_ms,
            duration_ms=int((run.updated_at - run.created_at).total_seconds() * 1000),
            cost_usd=0.0,
        ),
        steps=[StepOut.model_validate(s, from_attributes=True) for s in run.steps],
    )


async def load_run(session: AsyncSession, run_id: uuid.UUID) -> RunDetail:
    session.expire_all()
    run = await session.scalar(
        select(AgentRun)
        .where(AgentRun.id == run_id)
        .options(selectinload(AgentRun.steps))
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise NotFoundError(f"agent run {run_id} not found")
    return run_detail(run)
