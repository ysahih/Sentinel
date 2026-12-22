"""Command-line entry points: ``python -m app.cli ingest-samples [--pack NAME]``,
``python -m app.cli new-token NAME ROLE`` and ``python -m app.cli purge [--dry-run]``."""

import argparse
import asyncio
import logging
import secrets
from typing import get_args

from app.agent.tools import CORE_TOOL_NAMES
from app.core.auth import ApiToken, Role, hash_token
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import create_engine, create_sessionmaker
from app.ingestion.loaders import EXTENSIONS
from app.ingestion.pipeline import Ingestor
from app.llm.factory import build_providers
from app.packs.registry import PackRegistry
from app.privacy.records import purge_expired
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


async def purge(*, dry_run: bool = False) -> dict[str, int]:
    settings = get_settings()
    engine = create_engine(settings)
    try:
        async with create_sessionmaker(engine)() as session:
            return await purge_expired(
                session,
                runs_days=settings.retention_runs_days,
                jobs_days=settings.retention_jobs_days,
                dry_run=dry_run,
            )
    finally:
        await engine.dispose()


def new_token(name: str, role: Role) -> tuple[str, ApiToken]:
    """A random token and the entry that grants it; only the hash goes into the config."""
    token = secrets.token_urlsafe(32)
    return token, ApiToken(name=name, role=role, sha256=hash_token(token))


def main() -> None:
    parser = argparse.ArgumentParser(prog="sentinel")
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("ingest-samples", help="ingest each pack's sample documents")
    seed.add_argument("--pack", action="append", help="limit to this pack (repeatable)")
    seed.add_argument("--force", action="store_true", help="re-index unchanged documents")
    issue = sub.add_parser("new-token", help="create an access token for SENTINEL_API_TOKENS")
    issue.add_argument("name", help="who or what the token is for, recorded on approvals")
    issue.add_argument("role", choices=get_args(Role))
    expire = sub.add_parser("purge", help="delete runs and jobs past their retention period")
    expire.add_argument("--dry-run", action="store_true", help="only count them")
    args = parser.parse_args()
    configure_logging("WARNING")
    if args.command == "ingest-samples":
        failures = asyncio.run(ingest_samples(args.pack, force=args.force))
        if failures:
            print(f"{failures} document(s) with failed extraction")
    elif args.command == "purge":
        counts = asyncio.run(purge(dry_run=args.dry_run))
        verb = "would delete" if args.dry_run else "deleted"
        print(f"{verb} {counts['agent_runs']} agent run(s) and {counts['jobs']} job(s)")
    elif args.command == "new-token":
        token, entry = new_token(args.name, args.role)
        print(f"token (give it to {entry.name}; it is not stored anywhere): {token}")
        print(f"entry for SENTINEL_API_TOKENS: {entry.model_dump_json()}")


if __name__ == "__main__":
    main()
