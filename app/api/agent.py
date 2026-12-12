import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.runner import TERMINAL, AgentRunner
from app.agent.runs import RunDetail, RunSummary, load_run
from app.api.deps import (
    Approver,
    Operator,
    PackDep,
    PrincipalDep,
    RateLimited,
    SessionDep,
    Viewer,
)
from app.db.models import AgentRun

router = APIRouter(tags=["agent"], dependencies=[Viewer])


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


@router.post(
    "/packs/{pack}/agent/runs",
    response_model=RunDetail,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Operator, RateLimited],
)
async def start_run(
    pack: PackDep, body: RunRequest, runner: RunnerDep, session: SessionDep, response: Response
) -> RunDetail:
    """Start an agent run. Write actions pause the run until approved."""
    run_id = await runner.start(pack, body.task)
    if body.wait:
        await runner.wait(run_id)
    detail = await load_run(session, run_id)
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
    return await load_run(session, run_id)


@router.post("/agent/runs/{run_id}/approval", response_model=RunDetail, dependencies=[Approver])
async def approve_action(
    run_id: uuid.UUID,
    body: ApprovalRequest,
    runner: RunnerDep,
    session: SessionDep,
    principal: PrincipalDep,
) -> RunDetail:
    """Approve or reject the write action a run is waiting on. The reviewer is recorded."""
    await runner.resume(
        run_id, approved=body.approved, comment=body.comment, reviewer=principal.name
    )
    if body.wait:
        await runner.wait(run_id)
    return await load_run(session, run_id)
