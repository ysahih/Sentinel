"""Long-lived resources shared by the HTTP app and the stdio MCP server."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.checkpoint import open_checkpointer
from app.agent.runner import AgentRunner
from app.core.config import Settings
from app.db.models import Document
from app.db.session import create_engine, create_sessionmaker
from app.llm.factory import Providers, build_providers
from app.packs.registry import PackRegistry
from app.retrieval.search import HybridSearcher, Reranker

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Runtime:
    settings: Settings
    registry: PackRegistry
    sessionmaker: async_sessionmaker[AsyncSession]
    providers: Providers
    runner: AgentRunner
    reranker: Reranker | None = None

    def searcher(self, session: AsyncSession) -> HybridSearcher:
        return HybridSearcher(
            session,
            self.providers.embedder,
            reranker=self.reranker,
            candidates=self.settings.retrieval_candidates,
        )


class IndexMismatchError(RuntimeError):
    """The stored vectors come from another embedding model than the configured one."""


async def check_index(sessionmaker: async_sessionmaker[AsyncSession], embedder: str) -> None:
    """Refuse to search vectors made by another model: they live in a different space, so
    results would look plausible and be wrong."""
    async with sessionmaker() as session:
        found = await session.scalars(
            select(Document.embedding_model).where(Document.embedding_model.is_not(None)).distinct()
        )
        others = sorted(name for name in found if name is not None and name != embedder)
    if others:
        raise IndexMismatchError(
            f"documents were indexed with {', '.join(others)} but this process embeds with "
            f"{embedder}; set the same embedding model, or re-index with "
            "`python -m app.cli ingest-samples --force` against a fresh database"
        )


@asynccontextmanager
async def open_runtime(
    settings: Settings,
    registry: PackRegistry,
    *,
    providers: Providers | None = None,
    reranker: Reranker | None = None,
) -> AsyncIterator[Runtime]:
    """Database engine, model providers, checkpointer and agent runner, closed on exit."""
    async with AsyncExitStack() as stack:
        engine = create_engine(settings)
        stack.push_async_callback(engine.dispose)
        sessionmaker = create_sessionmaker(engine)
        if providers is None:
            providers = build_providers(settings)
            stack.push_async_callback(providers.aclose)
        runner = AgentRunner(
            sessionmaker=sessionmaker,
            registry=registry,
            providers=providers,
            settings=settings,
            checkpointer=await stack.enter_async_context(open_checkpointer(settings)),
        )
        stack.push_async_callback(runner.aclose)
        try:
            await check_index(sessionmaker, providers.embedder.name)
            await runner.recover()
        except (SQLAlchemyError, OSError):
            logger.warning("could not check the index or interrupted agent runs")
        yield Runtime(settings, registry, sessionmaker, providers, runner, reranker)
