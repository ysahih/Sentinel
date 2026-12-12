"""Runs agent graphs in the background and persists their trace."""

import asyncio
import logging
import uuid
from collections.abc import Mapping
from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.context import ToolContext
from app.agent.core_tools import CORE_TOOLS
from app.agent.graph import AgentDeps, AgentError, StepKind, build_graph, to_jsonable
from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.db.models import AgentRun, AgentStep
from app.llm.base import ChatResult
from app.llm.factory import Providers
from app.packs.loader import Pack
from app.packs.registry import PackRegistry
from app.retrieval.search import HybridSearcher

logger = logging.getLogger(__name__)

RunStatus = Literal["running", "awaiting_approval", "completed", "failed"]
TERMINAL: frozenset[str] = frozenset({"completed", "failed"})
GENERIC_INSTRUCTIONS = "You assist users with the documents of the '{title}' collection."


class DbStepRecorder:
    """Writes each step in its own transaction so progress is visible while the run works."""

    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], run_id: uuid.UUID, next_index: int
    ) -> None:
        self._sessionmaker = sessionmaker
        self._run_id = run_id
        self._next = next_index

    @classmethod
    async def for_run(
        cls, sessionmaker: async_sessionmaker[AsyncSession], run_id: uuid.UUID
    ) -> "DbStepRecorder":
        async with sessionmaker() as session:
            last = await session.scalar(
                select(func.max(AgentStep.index)).where(AgentStep.run_id == run_id)
            )
        return cls(sessionmaker, run_id, 0 if last is None else last + 1)

    async def record(
        self,
        kind: StepKind,
        *,
        name: str | None = None,
        input: Mapping[str, Any] | None = None,
        output: Any = None,
        error: str | None = None,
        usage: ChatResult | None = None,
        latency_ms: float = 0.0,
    ) -> int:
        index = self._next
        self._next += 1
        input_tokens = usage.input_tokens if usage else 0
        output_tokens = usage.output_tokens if usage else 0
        llm_ms = int(usage.latency_ms) if usage else 0
        async with self._sessionmaker() as session:
            session.add(
                AgentStep(
                    run_id=self._run_id,
                    index=index,
                    kind=kind,
                    name=name,
                    input=to_jsonable(dict(input)) if input is not None else None,
                    output=to_jsonable(output) if output is not None else None,
                    error=error,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=int(latency_ms) or llm_ms,
                )
            )
            await session.execute(
                update(AgentRun)
                .where(AgentRun.id == self._run_id)
                .values(
                    step_count=index + 1,
                    input_tokens=AgentRun.input_tokens + input_tokens,
                    output_tokens=AgentRun.output_tokens + output_tokens,
                    llm_latency_ms=AgentRun.llm_latency_ms + llm_ms,
                )
            )
            await session.commit()
        return index


class AgentRunner:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        registry: PackRegistry,
        providers: Providers,
        settings: Settings,
        checkpointer: BaseCheckpointSaver[str],
    ) -> None:
        self._sessionmaker = sessionmaker
        self._registry = registry
        self._providers = providers
        self._settings = settings
        self._graph = build_graph(checkpointer)
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    async def recover(self) -> int:
        """Fail runs left 'running' by a previous process. Runs awaiting approval survive."""
        async with self._sessionmaker() as session:
            result = await session.execute(
                update(AgentRun)
                .where(AgentRun.status == "running")
                .values(status="failed", error="interrupted by a server restart")
            )
            await session.commit()
        return int(getattr(result, "rowcount", 0) or 0)

    async def start(self, pack: Pack, task: str) -> uuid.UUID:
        async with self._sessionmaker() as session:
            run = AgentRun(
                pack=pack.name,
                task=task,
                status="running",
                model=self._providers.chat.name,
                step_count=0,
                input_tokens=0,
                output_tokens=0,
                llm_latency_ms=0,
            )
            session.add(run)
            await session.commit()
            run_id = run.id
        self._spawn(run_id, pack, {"task": task})
        return run_id

    async def resume(
        self,
        run_id: uuid.UUID,
        *,
        approved: bool,
        comment: str | None,
        reviewer: str = "anonymous",
    ) -> None:
        async with self._sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
            if run is None:
                raise NotFoundError(f"agent run {run_id} not found")
            if run.status != "awaiting_approval":
                raise ConflictError(f"agent run {run_id} is {run.status}, not awaiting approval")
            run.status = "running"
            run.pending_action = None
            await session.commit()
            pack = self._registry.get(run.pack)
        self._spawn(
            run_id,
            pack,
            Command(resume={"approved": approved, "comment": comment or "", "reviewer": reviewer}),
        )

    async def wait(self, run_id: uuid.UUID) -> None:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.wait({task}, timeout=self._settings.agent_run_timeout_s)

    async def aclose(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    def _spawn(self, run_id: uuid.UUID, pack: Pack, payload: Any) -> None:
        task = asyncio.create_task(self._execute(run_id, pack, payload), name=f"agent-{run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))

    async def _execute(self, run_id: uuid.UUID, pack: Pack, payload: Any) -> None:
        settings = self._settings
        status: RunStatus = "failed"
        values: dict[str, Any] = {}
        async with self._sessionmaker() as session:
            deps = AgentDeps(
                chat=self._providers.chat,
                tools={**CORE_TOOLS, **pack.tools},
                ctx=ToolContext(
                    pack=pack,
                    session=session,
                    searcher=HybridSearcher(
                        session,
                        self._providers.embedder,
                        candidates=settings.retrieval_candidates,
                    ),
                    chat=self._providers.chat,
                    run_id=run_id,
                ),
                recorder=await DbStepRecorder.for_run(self._sessionmaker, run_id),
                instructions=pack.prompts.get("system")
                or GENERIC_INSTRUCTIONS.format(title=pack.manifest.title),
                max_steps=settings.agent_max_steps,
                tool_timeout_s=settings.agent_tool_timeout_s,
            )
            config: Any = {
                "configurable": {"thread_id": str(run_id), "agent": deps},
                "recursion_limit": 4 * settings.agent_max_steps + 20,
            }
            try:
                await asyncio.wait_for(
                    self._graph.ainvoke(payload, config), settings.agent_run_timeout_s
                )
                snapshot = await self._graph.aget_state(config)
                if snapshot.interrupts:
                    status = "awaiting_approval"
                    values["pending_action"] = to_jsonable(snapshot.interrupts[0].value)
                else:
                    status = "completed"
                    values["final"] = snapshot.values.get("final")
            except TimeoutError:
                values["error"] = f"run timed out after {settings.agent_run_timeout_s:.0f}s"
            except AgentError as exc:
                values["error"] = str(exc)
            except asyncio.CancelledError:
                values["error"] = "run cancelled"
                await self._save(run_id, "failed", values)
                raise
            except Exception:
                logger.exception("agent run failed", extra={"run_id": str(run_id)})
                values["error"] = "internal error"
        await self._save(run_id, status, values)
        logger.info("agent run segment done", extra={"run_id": str(run_id), "status": status})

    async def _save(self, run_id: uuid.UUID, status: RunStatus, values: dict[str, Any]) -> None:
        async with self._sessionmaker() as session:
            await session.execute(
                update(AgentRun).where(AgentRun.id == run_id).values(status=status, **values)
            )
            await session.commit()
