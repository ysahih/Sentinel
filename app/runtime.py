"""Long-lived resources shared by the HTTP app and the stdio MCP server."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.checkpoint import open_checkpointer
from app.agent.runner import AgentRunner
from app.core.config import Settings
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
            await runner.recover()
        except (SQLAlchemyError, OSError):
            logger.warning("could not check for interrupted agent runs")
        yield Runtime(settings, registry, sessionmaker, providers, runner, reranker)
