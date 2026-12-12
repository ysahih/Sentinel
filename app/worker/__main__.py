"""Run the background worker: ``python -m app.worker``. Stops cleanly on SIGINT or SIGTERM."""

import asyncio
import signal

from app.agent.tools import CORE_TOOL_NAMES
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import create_engine, create_sessionmaker
from app.llm.factory import build_providers
from app.packs.registry import PackRegistry
from app.worker.runner import Worker


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    engine = create_engine(settings)
    providers = build_providers(settings)
    try:
        worker = Worker(
            sessionmaker=create_sessionmaker(engine),
            registry=PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES),
            providers=providers,
            settings=settings,
        )
        await worker.run(stop)
    finally:
        await providers.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
