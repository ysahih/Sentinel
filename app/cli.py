"""Command-line entry points: ``python -m app.cli ingest-samples [--pack NAME]``."""

import argparse
import asyncio
import logging

from app.agent.tools import CORE_TOOL_NAMES
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import create_engine, create_sessionmaker
from app.ingestion.loaders import EXTENSIONS
from app.ingestion.pipeline import Ingestor
from app.llm.factory import build_providers
from app.packs.registry import PackRegistry
from app.processing import process_document

logger = logging.getLogger("sentinel.cli")


async def ingest_samples(pack_names: list[str] | None, force: bool = False) -> int:
    settings = get_settings()
    registry = PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES)
    providers = build_providers(settings)
    engine = create_engine(settings)
    sessionmaker = create_sessionmaker(engine)
    failures = 0
    try:
        for pack in registry:
            if pack_names and pack.name not in pack_names:
                continue
            files = sorted(p for p in pack.data_dir.glob("*/*") if p.suffix.lower() in EXTENSIONS)
            for path in files:
                async with sessionmaker() as session:
                    ingestor = Ingestor(
                        session,
                        embedder=providers.embedder,
                        chat=providers.chat,
                        chunk_max_tokens=settings.chunk_max_tokens,
                        chunk_overlap_ratio=settings.chunk_overlap_ratio,
                    )
                    processed = await process_document(
                        ingestor,
                        pack,
                        filename=path.name,
                        content=path.read_bytes(),
                        document_type=path.parent.name,
                        force=force,
                    )
                result = processed.ingest
                doc = result.document
                if doc.extraction_status == "failed":
                    failures += 1
                alerts = f"  alerts={len(processed.alerts)}" if processed.alerts else ""
                print(
                    f"{pack.name:8} {result.outcome:9} {doc.chunk_count:3} chunks  "
                    f"extraction={doc.extraction_status:14} {path.name}{alerts}"
                )
    finally:
        await providers.aclose()
        await engine.dispose()
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(prog="sentinel")
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("ingest-samples", help="ingest each pack's sample documents")
    seed.add_argument("--pack", action="append", help="limit to this pack (repeatable)")
    seed.add_argument("--force", action="store_true", help="re-index unchanged documents")
    args = parser.parse_args()
    configure_logging("WARNING")
    if args.command == "ingest-samples":
        failures = asyncio.run(ingest_samples(args.pack, force=args.force))
        if failures:
            print(f"{failures} document(s) with failed extraction")


if __name__ == "__main__":
    main()
