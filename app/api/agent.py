import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.agent.runner import TERMINAL, AgentRunner
from app.api.deps import PackDep, SessionDep
from app.core.errors import NotFoundError
from app.db.models import AgentRun

router = APIRouter(tags=["agent"])


def get_runner(request: Request) -> AgentRunner:
    runner: AgentRunner = request.app.state.agent
    return runner


RunnerDep = Annotated[AgentRunner, Depends(get_runner)]


class RunRequest(BaseModel):
    task: str = Field(min_length=3, max_length=4000)
    wait: bool = Field(default=False, description="Block until the run completes or pauses")


class ApprovalRequest(BaseModel):
    approved: bool
    comment: str | None = Field(default=None, max_length=1000)
    wait: bool = False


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


def _detail(run: AgentRun) -> RunDetail:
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


async def _load(session: SessionDep, run_id: uuid.UUID) -> RunDetail:
    session.expire_all()
    run = await session.scalar(
        select(AgentRun)
        .where(AgentRun.id == run_id)
        .options(selectinload(AgentRun.steps))
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise NotFoundError(f"agent run {run_id} not found")
    return _detail(run)


@router.post(
    "/packs/{pack}/agent/runs", response_model=RunDetail, status_code=status.HTTP_202_ACCEPTED
)
async def start_run(
    pack: PackDep, body: RunRequest, runner: RunnerDep, session: SessionDep, response: Response
) -> RunDetail:
    """Start an agent run. Write actions pause the run until approved."""
    run_id = await runner.start(pack, body.task)
    if body.wait:
        await runner.wait(run_id)
    detail = await _load(session, run_id)
    if detail.status in TERMINAL:
        response.status_code = status.HTTP_200_OK
    return detail


@router.get("/packs/{pack}/agent/runs", response_model=list[RunSummary])
async def list_runs(
    pack: PackDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RunSummary]:
    runs = await session.scalars(
        select(AgentRun)
        .where(AgentRun.pack == pack.name)
        .order_by(AgentRun.created_at.desc())
        .limit(limit)
    )
    return [RunSummary.model_validate(r, from_attributes=True) for r in runs]


@router.get("/agent/runs/{run_id}", response_model=RunDetail)
async def get_run(run_id: uuid.UUID, session: SessionDep) -> RunDetail:
    """Run trace: steps, tool calls, tokens, latency and cost."""
    return await _load(session, run_id)


@router.post("/agent/runs/{run_id}/approval", response_model=RunDetail)
async def approve_action(
    run_id: uuid.UUID, body: ApprovalRequest, runner: RunnerDep, session: SessionDep
) -> RunDetail:
    """Approve or reject the write action a run is waiting on."""
    await runner.resume(run_id, approved=body.approved, comment=body.comment)
    if body.wait:
        await runner.wait(run_id)
    return await _load(session, run_id)
