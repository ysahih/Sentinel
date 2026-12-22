"""Background processing: claims queued jobs and polls the watched folder for new files."""

import asyncio
import hashlib
import logging
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError, NotFoundError, ValidationFailedError
from app.db.models import Job
from app.ingestion.loaders import EXTENSIONS
from app.ingestion.pipeline import Ingestor
from app.llm.factory import Providers
from app.packs.registry import PackRegistry
from app.privacy.records import purge_expired
from app.processing import process_document
from app.worker import queue

logger = logging.getLogger(__name__)
PURGE_INTERVAL_S = 3600.0


@dataclass
class FolderWatcher:
    """Enqueues files laid out as ``<root>/<pack>/<document_type>/<file>``.

    A file is picked up once its size and modification time stop changing between two
    scans, so partially copied files are not ingested. The job key includes the content
    hash: an unchanged file is never enqueued twice, an edited one is processed again.
    """

    root: Path
    registry: PackRegistry
    sessionmaker: async_sessionmaker[AsyncSession]
    max_attempts: int = 3
    _seen: dict[Path, tuple[int, int]] = field(default_factory=dict)
    _done: dict[Path, tuple[int, int]] = field(default_factory=dict)

    def _candidates(self) -> list[tuple[str, str, Path]]:
        found = []
        for pack in self.registry:
            declared = {t.name for t in pack.manifest.document_types}
            pack_dir = self.root / pack.name
            if not pack_dir.is_dir():
                continue
            for type_dir in sorted(p for p in pack_dir.iterdir() if p.name in declared):
                for path in sorted(type_dir.iterdir()):
                    if path.is_file() and path.suffix.lower() in EXTENSIONS:
                        found.append((pack.name, type_dir.name, path))
        return found

    async def scan(self) -> int:
        """Enqueue settled files; returns how many new jobs were created."""
        created = 0
        for pack, document_type, path in self._candidates():
            stat = path.stat()
            signature = (stat.st_size, stat.st_mtime_ns)
            previous, self._seen[path] = self._seen.get(path), signature
            if previous != signature or self._done.get(path) == signature:
                continue
            content = path.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            relative = path.relative_to(self.root).as_posix()
            async with self.sessionmaker() as session:
                result = await queue.enqueue(
                    session,
                    pack=pack,
                    kind=queue.INGEST,
                    source="watch",
                    dedup_key=f"watch:{digest}:{relative}"[:255],
                    payload={"filename": path.name, "document_type": document_type},
                    content=content,
                    max_attempts=self.max_attempts,
                )
            self._done[path] = signature
            if result.created:
                created += 1
                logger.info("file enqueued", extra={"pack": pack, "path": relative})
        return created


class Worker:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        registry: PackRegistry,
        providers: Providers,
        settings: Settings,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._registry = registry
        self._providers = providers
        self._settings = settings
        self.watcher = (
            FolderWatcher(
                settings.watch_dir,
                registry,
                sessionmaker,
                max_attempts=settings.worker_max_attempts,
            )
            if settings.watch_dir is not None
            else None
        )

    async def run_once(self) -> bool:
        """Process at most one job; returns whether one was claimed."""
        async with self._sessionmaker() as session:
            job = await queue.claim(session, lease_s=self._settings.worker_lease_s)
        if job is None:
            return False
        started = time.perf_counter()
        try:
            result, document_id = await self._execute(job)
        except (ValidationFailedError, NotFoundError) as exc:
            await self._fail(job, exc, retryable=False)
        except Exception as exc:
            await self._fail(job, exc, retryable=True)
        else:
            async with self._sessionmaker() as session:
                await queue.complete(session, job.id, result, document_id)
            logger.info(
                "job succeeded",
                extra={
                    "job_id": str(job.id),
                    "pack": job.pack,
                    "duration_ms": round((time.perf_counter() - started) * 1000),
                    **result,
                },
            )
        return True

    async def drain(self) -> int:
        """Process jobs until none is due; returns how many were processed."""
        count = 0
        while await self.run_once():
            count += 1
        return count

    async def _fail(self, job: Job, exc: Exception, *, retryable: bool) -> None:
        message = str(exc) if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}"
        async with self._sessionmaker() as session:
            status = await queue.fail(
                session,
                job.id,
                message,
                retryable=retryable,
                backoff_s=self._settings.worker_backoff_s,
            )
        logger.warning(
            "job failed",
            extra={"job_id": str(job.id), "pack": job.pack, "status": status, "error": message},
        )

    async def _execute(self, job: Job) -> tuple[dict[str, Any], uuid.UUID | None]:
        if job.kind != queue.INGEST:
            raise ValidationFailedError(f"unknown job kind {job.kind!r}")
        pack = self._registry.get(job.pack)
        async with self._sessionmaker() as session:
            content = await session.scalar(select(Job.content).where(Job.id == job.id))
            if content is None:
                raise ValidationFailedError("job has no content")
            ingestor = Ingestor(
                session,
                embedder=self._providers.embedder,
                chat=self._providers.chat,
                chunk_max_tokens=self._settings.chunk_max_tokens,
                chunk_overlap_ratio=self._settings.chunk_overlap_ratio,
            )
            processed = await process_document(
                ingestor,
                pack,
                filename=str(job.payload["filename"]),
                content=content,
                document_type=str(job.payload["document_type"]),
            )
        document = processed.ingest.document
        return (
            {
                "outcome": processed.ingest.outcome,
                "document_id": str(document.id),
                "extraction_status": document.extraction_status,
                "alert_ids": [str(a.id) for a in processed.alerts],
            },
            document.id,
        )

    async def _loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                busy = await self.run_once()
            except Exception:
                logger.exception("worker iteration failed")
                busy = False
            if not busy:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), self._settings.worker_poll_interval_s)

    async def _watch(self, stop: asyncio.Event) -> None:
        assert self.watcher is not None
        while not stop.is_set():
            try:
                await self.watcher.scan()
            except Exception:
                logger.exception("folder scan failed")
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self._settings.watch_interval_s)

    async def _purge(self, stop: asyncio.Event) -> None:
        settings = self._settings
        while not stop.is_set():
            try:
                async with self._sessionmaker() as session:
                    counts = await purge_expired(
                        session,
                        runs_days=settings.retention_runs_days,
                        jobs_days=settings.retention_jobs_days,
                    )
                if any(counts.values()):
                    logger.info("expired records deleted", extra=counts)
            except Exception:
                logger.exception("retention purge failed")
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), PURGE_INTERVAL_S)

    async def run(self, stop: asyncio.Event) -> None:
        """Run until ``stop`` is set; a job in progress finishes first."""
        tasks = [
            asyncio.create_task(self._loop(stop)) for _ in range(self._settings.worker_concurrency)
        ]
        if self.watcher is not None:
            tasks.append(asyncio.create_task(self._watch(stop)))
        if self._settings.retention_runs_days or self._settings.retention_jobs_days:
            tasks.append(asyncio.create_task(self._purge(stop)))
        logger.info(
            "worker started",
            extra={
                "concurrency": self._settings.worker_concurrency,
                "watch_dir": str(self._settings.watch_dir) if self._settings.watch_dir else None,
            },
        )
        await asyncio.gather(*tasks)
