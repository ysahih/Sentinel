import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import PackDep, SessionDep, Viewer
from app.api.webhooks import JobOut
from app.core.errors import NotFoundError
from app.db.models import Job
from app.worker.queue import JobStatus

router = APIRouter(tags=["jobs"], dependencies=[Viewer])


@router.get("/packs/{pack}/jobs")
async def list_jobs(
    pack: PackDep,
    session: SessionDep,
    status: Annotated[JobStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[JobOut]:
    query = select(Job).where(Job.pack == pack.name).order_by(Job.created_at.desc()).limit(limit)
    if status:
        query = query.where(Job.status == status)
    return [JobOut.model_validate(j) for j in await session.scalars(query)]


@router.get("/jobs/{job_id}")
async def get_job(job_id: uuid.UUID, session: SessionDep) -> JobOut:
    job = await session.get(Job, job_id)
    if job is None:
        raise NotFoundError(f"job {job_id} not found")
    return JobOut.model_validate(job)
