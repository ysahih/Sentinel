"""``python -m app.evals run --pack it-ops`` and ``python -m app.evals report``."""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.agent.tools import CORE_TOOL_NAMES
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.evals.dataset import load_golden
from app.evals.report import render
from app.evals.runner import SUITES, EvalConfig, evaluate
from app.packs.registry import PackRegistry
from app.retrieval.rerank import CrossEncoderReranker
from app.runtime import open_runtime

RESULTS_DIR = Path("evals/results")


async def run(args: argparse.Namespace) -> Path:
    settings = get_settings()
    registry = PackRegistry.discover(settings.packs_dirs, CORE_TOOL_NAMES)
    pack = registry.get(args.pack)
    config = EvalConfig(mode=args.mode, top_k=args.top_k, rerank=args.rerank)
    reranker = CrossEncoderReranker(settings.rerank_model) if args.rerank else None
    async with open_runtime(settings, registry, reranker=reranker) as runtime:
        result = await evaluate(
            runtime,
            pack,
            load_golden(pack.root),
            suites=args.suites,
            config=config,
            limit=args.limit,
        )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    model = result["chat_model"].replace("/", "_").replace(":", "_")
    out: Path = args.out
    path = out / f"{stamp}-{pack.name}-{model}-{config.name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for suite, body in result["suites"].items():
        print(suite, json.dumps(body["metrics"], ensure_ascii=False))
    print(f"saved {path}")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.evals")
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", help="Evaluate one pack with the configured providers")
    run_parser.add_argument("--pack", required=True)
    run_parser.add_argument(
        "--suites",
        type=lambda s: s.split(","),
        default=list(SUITES),
        help=f"Comma-separated subset of {','.join(SUITES)}",
    )
    run_parser.add_argument("--mode", choices=["hybrid", "vector", "keyword"], default="hybrid")
    run_parser.add_argument("--top-k", type=int, default=8)
    run_parser.add_argument("--rerank", action="store_true")
    run_parser.add_argument("--limit", type=int, default=None)
    run_parser.add_argument("--out", type=Path, default=RESULTS_DIR)
    report_parser = sub.add_parser("report", help="Render saved results as Markdown")
    report_parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args()
    if args.command == "report":
        files = args.files or sorted(RESULTS_DIR.glob("*.json"))
        sys.stdout.write(render(files))
        return
    configure_logging(get_settings().log_level, stream=sys.stderr)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
