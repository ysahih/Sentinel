"""A small Postgres job queue: idempotent enqueue, ``SKIP LOCKED`` claims, retries with backoff."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError
from app.db.models import Job

JobSource = Literal["webhook", "watch", "api"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]
INGEST = "ingest_document"


def payload_hash(payload: dict[str, Any], content: bytes | None) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps(payload, sort_keys=True).encode())
    digest.update(content or b"")
    return digest.hexdigest()


@dataclass(frozen=True)
class Enqueued:
    job: Job
    created: bool


async def enqueue(
    session: AsyncSession,
    *,
    pack: str,
    kind: str,
    source: JobSource,
    dedup_key: str,
    payload: dict[str, Any],
    content: bytes | None = None,
    max_attempts: int = 3,
) -> Enqueued:
    """Insert a job unless its key exists; a key may only be reused for the same payload.

    The unique constraint on ``(pack, dedup_key)`` makes concurrent identical requests safe:
    exactly one insert wins and every caller gets the same job back.
    """
    fingerprint = payload_hash(payload, content)
    job_id = await session.scalar(
        insert(Job)
        .values(
            id=uuid.uuid4(),
            pack=pack,
            kind=kind,
            source=source,
            dedup_key=dedup_key,
            payload_hash=fingerprint,
            payload=payload,
            content=content,
            status="queued",
            attempts=0,
            max_attempts=max_attempts,
        )
        .on_conflict_do_nothing(index_elements=["pack", "dedup_key"])
        .returning(Job.id)
    )
    await session.commit()
    if job_id is not None:
        job = await session.get(Job, job_id)
        assert job is not None
        return Enqueued(job, created=True)
    existing = await session.scalar(select(Job).where(Job.pack == pack, Job.dedup_key == dedup_key))
    assert existing is not None
    if existing.payload_hash != fingerprint:
        raise ConflictError(f"idempotency key {dedup_key!r} was already used with another payload")
    return Enqueued(existing, created=False)


async def claim(session: AsyncSession, *, lease_s: float) -> Job | None:
    """Take the oldest due job. A running job whose lease expired is taken back."""
    now = datetime.now(UTC)
    stale = now - timedelta(seconds=lease_s)
    job = await session.scalar(
        select(Job)
        .where(
            or_(
                (Job.status == "queued") & (Job.run_after <= now),
                (Job.status == "running") & (Job.locked_at < stale),
            )
        )
        .order_by(Job.run_after, Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if job is None:
        await session.rollback()
        return None
    job.status = "running"
    job.attempts += 1
    job.locked_at = now
    await session.commit()
    return job


async def complete(
    session: AsyncSession, job_id: uuid.UUID, result: dict[str, Any], document_id: uuid.UUID | None
) -> None:
    await session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(
            status="succeeded",
            result=result,
            document_id=document_id,
            error=None,
            locked_at=None,
            content=None,
        )
    )
    await session.commit()


async def fail(
    session: AsyncSession,
    job_id: uuid.UUID,
    error: str,
    *,
    retryable: bool,
    backoff_s: float,
) -> JobStatus:
    """Requeue with exponential backoff while attempts remain, otherwise mark failed."""
    job = await session.get(Job, job_id)
    assert job is not None
    status: JobStatus = "queued" if retryable and job.attempts < job.max_attempts else "failed"
    job.status = status
    job.error = error[:2000]
    job.locked_at = None
    if status == "queued":
        delay = backoff_s * 2 ** (job.attempts - 1)
        job.run_after = datetime.now(UTC) + timedelta(seconds=delay)
    await session.commit()
    return status
