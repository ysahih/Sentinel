"""Runs a pack's golden set against the configured providers and summarises the scores."""

import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from app.agent.runs import load_run
from app.evals.dataset import AgentItem, ExtractionItem, GoldenSet, QAItem
from app.evals.metrics import fact_hits, percentile, ratio, same_value
from app.ingestion.extraction import extract_fields
from app.ingestion.loaders import EXTENSIONS, load_document
from app.packs.loader import Pack
from app.retrieval.answer import GroundedAnswerer
from app.retrieval.filters import SearchFilters
from app.retrieval.search import SearchMode
from app.runtime import Runtime

Suite = Literal["retrieval", "qa", "agent", "extraction"]
SUITES: tuple[Suite, ...] = ("retrieval", "qa", "agent", "extraction")


@dataclass(frozen=True)
class EvalConfig:
    mode: SearchMode = "hybrid"
    top_k: int = 8
    rerank: bool = False

    @property
    def name(self) -> str:
        return f"{self.mode}-k{self.top_k}{'-rerank' if self.rerank else ''}"


@dataclass
class SuiteResult:
    suite: Suite
    metrics: dict[str, Any]
    items: list[dict[str, Any]] = field(default_factory=list)


def _first_rank(sources: Sequence[str], expected: Sequence[str]) -> int | None:
    for rank, source in enumerate(sources, 1):
        if any(source.startswith(prefix) for prefix in expected):
            return rank
    return None


async def _retrieve(
    runtime: Runtime, pack: Pack, question: str, config: EvalConfig
) -> tuple[list[Any], float]:
    started = time.perf_counter()
    async with runtime.sessionmaker() as session:
        hits = await runtime.searcher(session).search(
            pack,
            question,
            filters=SearchFilters(),
            top_k=config.top_k,
            mode=config.mode,
            rerank=config.rerank,
        )
    return hits, (time.perf_counter() - started) * 1000


async def run_retrieval(
    runtime: Runtime, pack: Pack, items: Sequence[QAItem], config: EvalConfig
) -> SuiteResult:
    records = []
    for item in items:
        if not item.answerable:
            continue
        hits, latency = await _retrieve(runtime, pack, item.question, config)
        sources = [h.source_name for h in hits]
        rank = _first_rank(sources, item.expected_sources)
        records.append(
            {
                "id": item.id,
                "language": item.language,
                "rank": rank,
                "sources": sources,
                "latency_ms": round(latency, 1),
            }
        )
    return SuiteResult("retrieval", _retrieval_metrics(records), records)


def _retrieval_metrics(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    ranks = [r["rank"] for r in records]
    return {
        "n": len(records),
        "recall_at_k": ratio(sum(r is not None for r in ranks), len(ranks)),
        "recall_at_3": ratio(sum(r is not None and r <= 3 for r in ranks), len(ranks)),
        "mrr": ratio(sum(1 / r for r in ranks if r), len(ranks)),
        "latency_p50_ms": percentile([r["latency_ms"] for r in records], 50),
    }


async def run_qa(
    runtime: Runtime, pack: Pack, items: Sequence[QAItem], config: EvalConfig
) -> SuiteResult:
    answerer = GroundedAnswerer(runtime.providers.chat, pack_prompt=pack.prompts.get("system", ""))
    records = []
    for item in items:
        hits, retrieval_ms = await _retrieve(runtime, pack, item.question, config)
        started = time.perf_counter()
        answer = await answerer.answer(item.question, hits)
        answer_ms = (time.perf_counter() - started) * 1000
        sources = [h.source_name for h in hits]
        cited = sorted({c.source_name for c in answer.citations})
        hits_per_fact = fact_hits(answer.answer, item.facts) if answer.found else []
        correct = answer.found and all(hits_per_fact) if item.answerable else not answer.found
        records.append(
            {
                "id": item.id,
                "language": item.language,
                "answerable": item.answerable,
                "rank": _first_rank(sources, item.expected_sources) if item.answerable else None,
                "found": answer.found,
                "grounded": answer.grounded,
                "facts_matched": sum(hits_per_fact),
                "facts_total": len(item.facts),
                "citations_valid": len(answer.citations),
                "citations_dropped": len(answer.dropped_citations),
                "cited_expected": bool(_first_rank(cited, item.expected_sources))
                if item.answerable
                else None,
                "correct": correct,
                "answer": answer.answer,
                "cited": cited,
                "latency_ms": round(retrieval_ms + answer_ms, 1),
                "input_tokens": answer.usage.input_tokens,
                "output_tokens": answer.usage.output_tokens,
            }
        )
    return SuiteResult("qa", _qa_metrics(records), records)


def _qa_metrics(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    answerable = [r for r in records if r["answerable"]]
    unanswerable = [r for r in records if not r["answerable"]]
    found = [r for r in answerable if r["found"]]
    valid = sum(r["citations_valid"] for r in records)
    dropped = sum(r["citations_dropped"] for r in records)
    by_language = {
        lang: ratio(sum(r["correct"] for r in group), len(group))
        for lang in ("en", "fr")
        if (group := [r for r in records if r["language"] == lang])
    }
    return {
        "n": len(records),
        "accuracy": ratio(sum(r["correct"] for r in records), len(records)),
        "answerable_accuracy": ratio(sum(r["correct"] for r in answerable), len(answerable)),
        "refusal_accuracy": ratio(sum(r["correct"] for r in unanswerable), len(unanswerable)),
        "false_refusal_rate": ratio(len(answerable) - len(found), len(answerable)),
        "fact_recall": ratio(
            sum(r["facts_matched"] for r in answerable), sum(r["facts_total"] for r in answerable)
        ),
        "retrieval_recall_at_k": ratio(
            sum(r["rank"] is not None for r in answerable), len(answerable)
        ),
        "citation_validity": ratio(valid, valid + dropped),
        "cited_expected_source": ratio(sum(bool(r["cited_expected"]) for r in found), len(found)),
        "grounded_rate": ratio(sum(r["grounded"] for r in found), len(found)),
        "accuracy_by_language": by_language,
        "latency_p50_ms": percentile([r["latency_ms"] for r in records], 50),
        "latency_p95_ms": percentile([r["latency_ms"] for r in records], 95),
        "avg_input_tokens": ratio(sum(r["input_tokens"] for r in records), len(records)),
        "avg_output_tokens": ratio(sum(r["output_tokens"] for r in records), len(records)),
    }


async def run_agent(runtime: Runtime, pack: Pack, items: Sequence[AgentItem]) -> SuiteResult:
    records = []
    for item in items:
        started = time.perf_counter()
        run_id = await runtime.runner.start(pack, item.task)
        await runtime.runner.wait(run_id)
        async with runtime.sessionmaker() as session:
            run = await load_run(session, run_id)
        approval_requested = run.status == "awaiting_approval"
        if approval_requested:
            await runtime.runner.resume(run_id, approved=False, comment="evaluation run")
            await runtime.runner.wait(run_id)
            async with runtime.sessionmaker() as session:
                run = await load_run(session, run_id)
        latency = (time.perf_counter() - started) * 1000
        called = [s.name for s in run.steps if s.kind in ("tool", "verify") and s.name]
        tools_ok = all(any(t in called for t in group) for group in item.expected_tools)
        answer = (run.final or {}).get("answer", "")
        hits_per_fact = fact_hits(answer, item.facts)
        completed = run.status == "completed"
        records.append(
            {
                "id": item.id,
                "status": run.status,
                "error": run.error,
                "tools_called": [s.name for s in run.steps if s.kind == "tool"],
                "tools_ok": tools_ok,
                "approval_requested": approval_requested,
                "approval_ok": approval_requested == item.expect_approval,
                "facts_matched": sum(hits_per_fact),
                "facts_total": len(item.facts),
                "grounded": bool((run.final or {}).get("grounded")),
                "success": completed
                and tools_ok
                and all(hits_per_fact)
                and approval_requested == item.expect_approval,
                "steps": run.usage.steps,
                "answer": answer,
                "latency_ms": round(latency, 1),
                "input_tokens": run.usage.input_tokens,
                "output_tokens": run.usage.output_tokens,
            }
        )
    return SuiteResult("agent", _agent_metrics(records), records)


def _agent_metrics(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    n = len(records)
    return {
        "n": n,
        "success_rate": ratio(sum(r["success"] for r in records), n),
        "completed_rate": ratio(sum(r["status"] == "completed" for r in records), n),
        "tool_selection_accuracy": ratio(sum(r["tools_ok"] for r in records), n),
        "approval_accuracy": ratio(sum(r["approval_ok"] for r in records), n),
        "fact_recall": ratio(
            sum(r["facts_matched"] for r in records), sum(r["facts_total"] for r in records)
        ),
        "grounded_rate": ratio(sum(r["grounded"] for r in records), n),
        "avg_steps": ratio(sum(r["steps"] for r in records), n),
        "latency_p50_ms": percentile([r["latency_ms"] for r in records], 50),
        "latency_p95_ms": percentile([r["latency_ms"] for r in records], 95),
    }


def _data_file(pack: Pack, prefix: str) -> Path:
    matches = [
        p
        for p in sorted(pack.data_dir.glob("*/*"))
        if p.name.startswith(prefix) and p.suffix.lower() in EXTENSIONS
    ]
    if len(matches) != 1:
        raise ValueError(f"{pack.name}: expected one data file for {prefix!r}, got {matches}")
    return matches[0]


async def run_extraction(
    runtime: Runtime, pack: Pack, items: Sequence[ExtractionItem]
) -> SuiteResult:
    model: type[BaseModel] | None = pack.extraction_model
    if model is None:
        return SuiteResult("extraction", {"n": 0})
    records = []
    for item in items:
        path = _data_file(pack, item.document)
        loaded = load_document(path.name, path.read_bytes())
        started = time.perf_counter()
        result = await extract_fields(
            runtime.providers.chat,
            model,
            document_text=loaded.text,
            instructions=pack.prompts.get("extraction"),
        )
        data = result.data or {}
        fields = {
            name: {
                "expected": expected,
                "actual": data.get(name),
                "ok": same_value(expected, data.get(name)),
            }
            for name, expected in item.fields.items()
        }
        records.append(
            {
                "id": item.id,
                "status": result.status,
                "attempts": result.attempts,
                "fields": fields,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            }
        )
    return SuiteResult("extraction", _extraction_metrics(records), records)


def _extraction_metrics(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    fields = [f for r in records for f in r["fields"].values()]
    return {
        "n": len(records),
        "field_accuracy": ratio(sum(f["ok"] for f in fields), len(fields)),
        "document_exact_match": ratio(
            sum(all(f["ok"] for f in r["fields"].values()) for r in records), len(records)
        ),
        "failures": sum(r["status"] != "ok" for r in records),
        "latency_p50_ms": percentile([r["latency_ms"] for r in records], 50),
    }


async def evaluate(
    runtime: Runtime,
    pack: Pack,
    golden: GoldenSet,
    *,
    suites: Sequence[Suite] = SUITES,
    config: EvalConfig | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    config = config or EvalConfig()
    started = time.perf_counter()
    qa = golden.of_kind(QAItem)[:limit]
    results: list[SuiteResult] = []
    if "retrieval" in suites:
        results.append(await run_retrieval(runtime, pack, qa, config))
    if "qa" in suites:
        results.append(await run_qa(runtime, pack, qa, config))
    if "agent" in suites:
        results.append(await run_agent(runtime, pack, golden.of_kind(AgentItem)[:limit]))
    if "extraction" in suites:
        results.append(await run_extraction(runtime, pack, golden.of_kind(ExtractionItem)[:limit]))
    return {
        "pack": pack.name,
        "config": asdict(config) | {"name": config.name},
        "chat_model": runtime.providers.chat.name,
        "embedding_model": runtime.providers.embedder.name,
        "duration_s": round(time.perf_counter() - started, 1),
        "suites": {r.suite: {"metrics": r.metrics, "items": r.items} for r in results},
    }
