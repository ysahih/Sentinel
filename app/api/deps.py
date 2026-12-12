from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, RateLimiter, Role, authenticate
from app.core.config import Settings
from app.db.session import session_scope
from app.ingestion.pipeline import Ingestor
from app.llm.factory import Providers
from app.packs.loader import Pack
from app.packs.registry import PackRegistry
from app.retrieval.search import HybridSearcher, Reranker


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in session_scope(request.app.state.sessionmaker):
        yield session


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_pack_registry(request: Request) -> PackRegistry:
    registry: PackRegistry = request.app.state.packs
    return registry


def get_providers(request: Request) -> Providers:
    providers: Providers = request.app.state.providers
    return providers


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
PackRegistryDep = Annotated[PackRegistry, Depends(get_pack_registry)]
ProvidersDep = Annotated[Providers, Depends(get_providers)]


def get_pack(pack: str, registry: PackRegistryDep) -> Pack:
    return registry.get(pack)


PackDep = Annotated[Pack, Depends(get_pack)]


def get_ingestor(session: SessionDep, providers: ProvidersDep, settings: SettingsDep) -> Ingestor:
    return Ingestor(
        session,
        embedder=providers.embedder,
        chat=providers.chat,
        chunk_max_tokens=settings.chunk_max_tokens,
        chunk_overlap_ratio=settings.chunk_overlap_ratio,
    )


IngestorDep = Annotated[Ingestor, Depends(get_ingestor)]


def get_searcher(
    request: Request, session: SessionDep, providers: ProvidersDep, settings: SettingsDep
) -> HybridSearcher:
    reranker: Reranker | None = request.app.state.reranker
    return HybridSearcher(
        session, providers.embedder, reranker=reranker, candidates=settings.retrieval_candidates
    )


SearcherDep = Annotated[HybridSearcher, Depends(get_searcher)]


def get_principal(
    settings: SettingsDep,
    authorization: Annotated[str | None, Header(include_in_schema=False)] = None,
) -> Principal:
    return authenticate(settings.api_tokens, settings.effective_anonymous_role, authorization)


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require(role: Role) -> Any:
    """Dependency that admits callers holding ``role`` (or a higher one)."""

    def check(principal: PrincipalDep) -> Principal:
        principal.require(role)
        return principal

    return Depends(check)


def rate_limited(request: Request, principal: PrincipalDep) -> None:
    """Applied to endpoints that call a language model or index files."""
    limiter: RateLimiter = request.app.state.rate_limiter
    client = request.client.host if request.client else "unknown"
    limiter.check(principal.name if principal.authenticated else f"ip:{client}")


Viewer = require("viewer")
Operator = require("operator")
Approver = require("approver")
RateLimited = Depends(rate_limited)
