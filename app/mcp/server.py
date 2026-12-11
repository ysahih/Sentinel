"""MCP server exposing every pack's read tools, grounded answers, agent runs and documents.

Write tools are not exposed directly: they run only inside agent runs, where Sentinel's
own approval step applies (a human approves through the REST API, not the MCP client).
"""

import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any

import mcp_types as types
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from app import __version__
from app.agent.context import ToolContext, ToolError
from app.agent.core_tools import CORE_TOOLS
from app.agent.graph import to_jsonable
from app.agent.runs import load_run
from app.agent.tools import ToolSpec
from app.core.errors import AppError
from app.db.models import Document
from app.packs.loader import Pack
from app.packs.registry import PackRegistry
from app.retrieval.answer import GroundedAnswerer
from app.retrieval.filters import SearchFilters
from app.runtime import Runtime

logger = logging.getLogger(__name__)

SEPARATOR = "__"
URI_SCHEME = "sentinel"
INSTRUCTIONS = (
    "Sentinel answers questions about document collections ('packs') with verified citations "
    "and runs analysis tools on them. Tool names are '<pack>__<tool>'. Prefer '<pack>__ask' "
    "for questions, the specialised tools for analyses, and '<pack>__run_agent' for "
    "multi-step tasks. Write actions happen only inside agent runs and wait for a human to "
    "approve them in Sentinel."
)


Handler = Callable[[Runtime, Pack | None, dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True)
class McpTool:
    pack: Pack | None
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Handler
    open_world: bool = False

    def describe(self) -> types.Tool:
        return types.Tool(
            name=self.name,
            description=self.description,
            input_schema=self.input_model.model_json_schema(),
            annotations=types.ToolAnnotations(
                read_only_hint=True, destructive_hint=False, open_world_hint=self.open_world
            ),
        )


class AskInput(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    document_types: list[str] | None = Field(
        default=None, description="Restrict retrieval to these document types"
    )


class RunAgentInput(BaseModel):
    task: str = Field(min_length=3, max_length=4000)
    wait: bool = Field(default=True, description="Wait until the run completes or pauses")


class GetRunInput(BaseModel):
    run_id: Annotated[uuid.UUID, Field(description="Id returned by '<pack>__run_agent'")]


def _spec_handler(spec: ToolSpec) -> Handler:
    async def handler(runtime: Runtime, pack: Pack | None, arguments: dict[str, Any]) -> Any:
        assert pack is not None
        async with runtime.sessionmaker() as session:
            ctx = ToolContext(
                pack=pack,
                session=session,
                searcher=runtime.searcher(session),
                chat=runtime.providers.chat,
            )
            return await spec.invoke(ctx, arguments)

    return handler


async def _ask(runtime: Runtime, pack: Pack | None, arguments: dict[str, Any]) -> Any:
    assert pack is not None
    body = AskInput.model_validate(arguments)
    async with runtime.sessionmaker() as session:
        hits = await runtime.searcher(session).search(
            pack,
            body.question,
            filters=SearchFilters(document_types=body.document_types),
            top_k=runtime.settings.retrieval_top_k,
            mode=runtime.settings.retrieval_mode,
            rerank=runtime.settings.rerank_enabled,
        )
    answer = await GroundedAnswerer(
        runtime.providers.chat, pack_prompt=pack.prompts.get("system", "")
    ).answer(body.question, hits)
    return answer.model_dump(mode="json", exclude={"sources", "dropped_citations"})


async def _run_agent(runtime: Runtime, pack: Pack | None, arguments: dict[str, Any]) -> Any:
    assert pack is not None
    body = RunAgentInput.model_validate(arguments)
    run_id = await runtime.runner.start(pack, body.task)
    if body.wait:
        await runtime.runner.wait(run_id)
    return await _run_view(runtime, run_id)


async def _get_run(runtime: Runtime, pack: Pack | None, arguments: dict[str, Any]) -> Any:
    return await _run_view(runtime, GetRunInput.model_validate(arguments).run_id)


async def _run_view(runtime: Runtime, run_id: uuid.UUID) -> dict[str, Any]:
    async with runtime.sessionmaker() as session:
        run = await load_run(session, run_id)
    view = run.model_dump(mode="json", exclude={"steps"})
    if run.status == "awaiting_approval":
        view["next"] = (
            f"A human must approve or reject the pending action: POST /agent/runs/{run_id}/approval"
        )
    return view


def build_tools(registry: PackRegistry) -> dict[str, McpTool]:
    tools: dict[str, McpTool] = {}
    for name in registry.names():
        pack = registry.get(name)
        title = pack.manifest.title
        specs = {**CORE_TOOLS, **pack.tools}
        for spec in specs.values():
            if spec.write:
                continue
            tool_name = f"{pack.name}{SEPARATOR}{spec.name}"
            tools[tool_name] = McpTool(
                pack,
                tool_name,
                f"[{title}] {spec.description}",
                spec.input_model,
                _spec_handler(spec),
            )
        for suffix, description, model, handler in (
            (
                "ask",
                "Answer a question from the documents with verified citations, or say it is "
                "not found.",
                AskInput,
                _ask,
            ),
            (
                "run_agent",
                "Run Sentinel's agent on a multi-step task. Write actions pause the run until a "
                "human approves them in Sentinel.",
                RunAgentInput,
                _run_agent,
            ),
        ):
            tool_name = f"{pack.name}{SEPARATOR}{suffix}"
            tools[tool_name] = McpTool(pack, tool_name, f"[{title}] {description}", model, handler)
    tools["get_agent_run"] = McpTool(
        None, "get_agent_run", "Get the status and result of an agent run.", GetRunInput, _get_run
    )
    return tools


def _result(value: Any) -> types.CallToolResult:
    data = to_jsonable(value)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structured_content=data if isinstance(data, dict) else {"result": data},
    )


def _error(message: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=message)], is_error=True
    )


def _document_uri(pack: str, document_id: uuid.UUID) -> str:
    return f"{URI_SCHEME}://{pack}/documents/{document_id}"


def _parse_uri(uri: str) -> tuple[str, uuid.UUID]:
    prefix = f"{URI_SCHEME}://"
    parts = uri.removeprefix(prefix).split("/") if uri.startswith(prefix) else []
    try:
        if len(parts) != 3 or parts[1] != "documents":
            raise ValueError(uri)
        return parts[0], uuid.UUID(parts[2])
    except ValueError as exc:
        raise MCPError(types.INVALID_PARAMS, f"unknown resource {uri!r}") from exc


RuntimeLifespan = Callable[[Server[Runtime]], AbstractAsyncContextManager[Runtime]]


def build_server(registry: PackRegistry, lifespan: RuntimeLifespan) -> Server[Runtime]:
    tools = build_tools(registry)

    async def list_tools(
        ctx: ServerRequestContext[Runtime], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[t.describe() for t in tools.values()])

    async def call_tool(
        ctx: ServerRequestContext[Runtime], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        tool = tools.get(params.name)
        if tool is None:
            return _error(f"unknown tool {params.name!r}")
        arguments = dict(params.arguments or {})
        try:
            tool.input_model.model_validate(arguments)
            return _result(await tool.handler(ctx.lifespan_context, tool.pack, arguments))
        except ValidationError as exc:
            return _error(f"invalid arguments: {exc.errors(include_url=False)[:3]}")
        except (ToolError, AppError) as exc:
            return _error(str(exc))

    async def list_resources(
        ctx: ServerRequestContext[Runtime], params: types.PaginatedRequestParams | None
    ) -> types.ListResourcesResult:
        async with ctx.lifespan_context.sessionmaker() as session:
            rows = await session.scalars(
                select(Document)
                .where(Document.pack.in_(registry.names()))
                .order_by(Document.pack, Document.source_name)
            )
            resources = [
                types.Resource(
                    uri=_document_uri(d.pack, d.id),
                    name=d.source_name,
                    title=d.title,
                    description=f"{d.pack} / {d.document_type}",
                    mime_type="text/plain",
                )
                for d in rows
            ]
        return types.ListResourcesResult(resources=resources)

    async def read_resource(
        ctx: ServerRequestContext[Runtime], params: types.ReadResourceRequestParams
    ) -> types.ReadResourceResult:
        pack_name, document_id = _parse_uri(params.uri)
        try:
            pack = registry.get(pack_name)
            async with ctx.lifespan_context.sessionmaker() as session:
                reader = ToolContext(pack=pack, session=session)
                document = await reader.read_document(str(document_id))
        except (ToolError, AppError) as exc:
            raise MCPError(types.INVALID_PARAMS, str(exc)) from exc
        return types.ReadResourceResult(
            contents=[
                types.TextResourceContents(
                    uri=params.uri, mime_type="text/plain", text=document.text
                )
            ]
        )

    return Server(
        "sentinel",
        version=__version__,
        title="Sentinel",
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_read_resource=read_resource,
    )


def fixed_lifespan(runtime: Runtime) -> RuntimeLifespan:
    """Lifespan for a server embedded in an app that already owns its runtime."""

    @asynccontextmanager
    async def lifespan(_: Server[Runtime]) -> AsyncIterator[Runtime]:
        yield runtime

    return lifespan
