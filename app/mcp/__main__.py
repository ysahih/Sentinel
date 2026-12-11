"""Run the MCP server over stdio: ``python -m app.mcp``."""

import sys
from contextlib import AbstractAsyncContextManager

import anyio
from mcp.server.stdio import stdio_server

from app.agent.tools import CORE_TOOL_NAMES
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.mcp.server import build_server
from app.packs.registry import PackRegistry
from app.runtime import Runtime, open_runtime


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, stream=sys.stderr)
    registry = PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES)

    def lifespan(_: object) -> AbstractAsyncContextManager[Runtime]:
        return open_runtime(settings, registry)

    server = build_server(registry, lifespan)

    async def serve() -> None:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())

    anyio.run(serve)


if __name__ == "__main__":
    main()
