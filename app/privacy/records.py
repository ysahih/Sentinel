"""Search, erasure and retention over everything Sentinel stores about a person.

A document leaves copies behind: its file and chunks, alerts that name it, the job that brought
it in, and agent runs that read it, whose trace and LangGraph checkpoints hold its text.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Text, cast, delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.db.models import AgentRun, AgentStep, Alert, Chunk, Document, Erasure, Job
from app.privacy.detect import find

_CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
_FINISHED_RUNS = ("completed", "failed")
_FINISHED_JOBS = ("succeeded", "failed")


@dataclass(frozen=True)
class DocumentHit:
    id: uuid.UUID
    source_name: str
    title: str | None
    passages: int


@dataclass(frozen=True)
class SearchReport:
    documents: list[DocumentHit]
    run_ids: list[uuid.UUID]


def _forms(term: str) -> tuple[str, set[str]]:
    """The term itself, and its identifiers independently of how they are written."""
    return " ".join(term.split()).casefold(), {m.canonical for m in find(term)}


def _mentions(value: str, term: str, identifiers: set[str]) -> bool:
    if term in " ".join(value.split()).casefold():
        return True
    return bool(identifiers) and any(m.canonical in identifiers for m in find(value))


async def search(session: AsyncSession, pack: str, term: str) -> SearchReport:
    """Where a person appears. ``term`` is a name or an identifier.

    An identifier matches in any spelling: 06 12 34 56 78 finds +33 6 12 34 56 78.
    """
    plain, identifiers = _forms(term)
    passages: dict[uuid.UUID, int] = {}
    chunks = await session.stream(
        select(Chunk.document_id, Chunk.context, Chunk.text).where(Chunk.pack == pack)
    )
    async for document_id, context, body in chunks:
        if _mentions(f"{context}\n{body}", plain, identifiers):
            passages[document_id] = passages.get(document_id, 0) + 1
    documents = []
    rows = await session.scalars(
        select(Document).where(Document.pack == pack).order_by(Document.source_name)
    )
    for d in rows:
        named = _mentions(f"{d.source_name}\n{d.title}\n{d.extracted}", plain, identifiers)
        if named or d.id in passages:
            documents.append(DocumentHit(d.id, d.source_name, d.title, passages.get(d.id, 0)))

    runs: set[uuid.UUID] = set()
    traces = await session.stream(
        select(AgentRun.id, AgentRun.task, cast(AgentRun.final, Text), _step_text())
        .outerjoin(AgentStep, AgentStep.run_id == AgentRun.id)
        .where(AgentRun.pack == pack)
    )
    async for run_id, *texts in traces:
        if run_id not in runs and _mentions("\n".join(t for t in texts if t), plain, identifiers):
            runs.add(run_id)
    return SearchReport(documents, sorted(runs))


def _step_text() -> ColumnElement[str]:
    return func.concat_ws(" ", cast(AgentStep.input, Text), cast(AgentStep.output, Text))


async def erase_document(
    session: AsyncSession, pack: str, document_id: uuid.UUID, *, requested_by: str
) -> Erasure:
    """Delete a document and every trace of it in one transaction, and record that it was done.

    Runs that read the document are deleted whole: their steps quote it, and removing single
    sentences from a trace would leave a record that looks complete and is not.
    """
    document = await session.scalar(
        select(Document).where(Document.pack == pack, Document.id == document_id).with_for_update()
    )
    if document is None:
        raise NotFoundError(f"document {document_id} not found in pack {pack!r}")

    marks = (str(document_id), document.source_name)
    runs = list(
        await session.execute(
            select(AgentRun.id, AgentRun.status)
            .outerjoin(AgentStep, AgentStep.run_id == AgentRun.id)
            .where(
                AgentRun.pack == pack,
                or_(
                    *(
                        column.contains(mark, autoescape=True)
                        for mark in marks
                        for column in (
                            AgentRun.task,
                            cast(AgentRun.final, Text),
                            cast(AgentRun.pending_action, Text),
                            _step_text(),
                        )
                    )
                ),
            )
            .distinct()
        )
    )
    busy = [str(run_id) for run_id, status in runs if status == "running"]
    if busy:
        raise ConflictError(f"agent run {', '.join(busy)} is reading this document; try again soon")
    run_ids = [run_id for run_id, _ in runs]

    erased = {
        "alerts": await _delete(
            session, Alert, or_(Alert.document_id == document_id, Alert.run_id.in_(run_ids))
        ),
        "jobs": await _delete(
            session,
            Job,
            Job.pack == pack,
            or_(
                Job.document_id == document_id,
                Job.payload["filename"].astext == document.source_name,
            ),
        ),
        "agent_runs": await _delete_runs(session, run_ids),
        "passages": document.chunk_count,
        "documents": 1,
    }
    record = Erasure(
        pack=pack,
        document_id=document_id,
        content_hash=document.content_hash,
        erased=erased,
        requested_by=requested_by,
    )
    await session.delete(document)
    session.add(record)
    await session.commit()
    await session.refresh(record)
    return record


async def purge_expired(
    session: AsyncSession,
    *,
    runs_days: int | None,
    jobs_days: int | None,
    dry_run: bool = False,
) -> dict[str, int]:
    """Delete finished runs and jobs past their retention period. ``None`` keeps them."""
    now = datetime.now(UTC)
    counts = {"agent_runs": 0, "jobs": 0}
    if runs_days is not None:
        run_ids = list(
            await session.scalars(
                select(AgentRun.id).where(
                    AgentRun.status.in_(_FINISHED_RUNS),
                    AgentRun.updated_at < now - timedelta(days=runs_days),
                )
            )
        )
        counts["agent_runs"] = len(run_ids)
        await _delete_runs(session, run_ids)
    if jobs_days is not None:
        counts["jobs"] = await _delete(
            session,
            Job,
            Job.status.in_(_FINISHED_JOBS),
            Job.updated_at < now - timedelta(days=jobs_days),
        )
    await (session.rollback() if dry_run else session.commit())
    return counts


async def _delete_runs(session: AsyncSession, run_ids: Iterable[uuid.UUID]) -> int:
    ids = list(run_ids)
    if not ids:
        return 0
    # LangGraph owns these tables; they are missing when checkpoints are kept in memory.
    for table in _CHECKPOINT_TABLES:
        if await session.scalar(select(func.to_regclass(table))) is not None:
            await session.execute(
                text(f"DELETE FROM {table} WHERE thread_id = ANY(:ids)"),  # noqa: S608
                {"ids": [str(i) for i in ids]},
            )
    return await _delete(session, AgentRun, AgentRun.id.in_(ids))


async def _delete(session: AsyncSession, model: Any, *where: ColumnElement[bool]) -> int:
    result = await session.execute(
        delete(model).where(*where).execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)
