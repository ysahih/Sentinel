from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.agent.tools import CORE_TOOL_NAMES
from app.api import chat, documents, health, packs
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.db.session import create_engine, create_sessionmaker
from app.llm.factory import Providers, build_providers
from app.packs.registry import PackRegistry
from app.retrieval.rerank import CrossEncoderReranker
from app.retrieval.search import Reranker


def create_app(
    settings: Settings | None = None,
    providers: Providers | None = None,
    reranker: Reranker | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.providers = providers or build_providers(settings)
        try:
            yield
        finally:
            if providers is None:
                await app.state.providers.aclose()
            await engine.dispose()

    app = FastAPI(title="Sentinel", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.packs = PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES)
    app.state.reranker = reranker or CrossEncoderReranker(settings.rerank_model)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(packs.router)
    app.include_router(documents.router)
    app.include_router(chat.router)
    return app
