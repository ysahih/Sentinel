import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app import __version__
from app.agent.tools import CORE_TOOL_NAMES
from app.api import (
    agent,
    alerts,
    auth,
    chat,
    documents,
    health,
    insights,
    jobs,
    packs,
    privacy,
    webhooks,
)
from app.api.security import SecurityHeaders
from app.api.web import mount_web
from app.core.auth import RateLimiter, authenticate
from app.core.config import Settings, get_settings
from app.core.errors import AppError, register_error_handlers
from app.core.logging import configure_logging
from app.llm.factory import Providers
from app.mcp.server import build_server, fixed_lifespan
from app.packs.registry import PackRegistry
from app.retrieval.rerank import CrossEncoderReranker
from app.retrieval.search import Reranker
from app.runtime import Runtime, open_runtime
from app.worker.runner import Worker


def create_app(
    settings: Settings | None = None,
    providers: Providers | None = None,
    reranker: Reranker | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            runtime = await stack.enter_async_context(
                open_runtime(
                    settings,
                    app.state.packs,
                    providers=providers,
                    reranker=app.state.reranker if settings.rerank_enabled else None,
                )
            )
            app.state.sessionmaker = runtime.sessionmaker
            app.state.providers = runtime.providers
            app.state.agent = runtime.runner
            if settings.worker_embedded:
                await stack.enter_async_context(_embedded_worker(runtime))
            if settings.mcp_http_enabled:
                manager = _mcp_session_manager(runtime, settings)
                await stack.enter_async_context(manager.run())
                app.state.mcp = manager
            yield

    app = FastAPI(title="Sentinel", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.add_middleware(SecurityHeaders)
    app.state.packs = PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES)
    app.state.reranker = reranker or CrossEncoderReranker(settings.rerank_model)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(packs.router)
    app.include_router(documents.router)
    app.include_router(privacy.router)
    app.include_router(chat.router)
    app.include_router(agent.router)
    app.include_router(webhooks.router)
    app.include_router(jobs.router)
    app.include_router(alerts.router)
    app.include_router(insights.router)
    mount_web(app, settings.web_dist_dir)
    if settings.mcp_http_enabled:
        app.router.routes.append(Route("/mcp", endpoint=_McpEndpoint(app)))
    return app


@asynccontextmanager
async def _embedded_worker(runtime: Runtime) -> AsyncIterator[None]:
    """Runs the worker inside the API process, for single-container deployments."""
    worker = Worker(
        sessionmaker=runtime.sessionmaker,
        registry=runtime.registry,
        providers=runtime.providers,
        settings=runtime.settings,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    try:
        yield
    finally:
        stop.set()
        await task


class _McpEndpoint:
    """ASGI endpoint delegating to the session manager created in the app's lifespan.

    MCP clients can start agent runs, so the operator role is required."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        settings: Settings = self._app.state.settings
        headers = dict(scope.get("headers", []))
        authorization = headers.get(b"authorization")
        try:
            principal = authenticate(
                settings.api_tokens,
                settings.effective_anonymous_role,
                authorization.decode("latin-1") if authorization else None,
            )
            principal.require("operator")
        except AppError as exc:
            response = JSONResponse(
                {"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status_code
            )
            await response(scope, receive, send)
            return
        manager: StreamableHTTPSessionManager = self._app.state.mcp
        await manager.handle_request(scope, receive, send)


def _mcp_session_manager(runtime: Runtime, settings: Settings) -> StreamableHTTPSessionManager:
    """Stateless streamable HTTP: no server-to-client requests are needed, so any replica works."""
    return StreamableHTTPSessionManager(
        app=build_server(runtime.registry, fixed_lifespan(runtime)),
        stateless=True,
        json_response=True,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.mcp_allowed_hosts,
            allowed_origins=settings.mcp_allowed_origins,
        ),
    )
