"""Markdown tables built only from saved result files."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

COLUMNS: dict[str, list[tuple[str, str]]] = {
    "retrieval": [("recall_at_k", "Recall@k"), ("recall_at_3", "Recall@3"), ("mrr", "MRR")],
    "qa": [
        ("accuracy", "Accuracy"),
        ("answerable_accuracy", "Answerable acc."),
        ("refusal_accuracy", "Refusal acc."),
        ("fact_recall", "Fact recall"),
        ("citation_validity", "Citation validity"),
        ("cited_expected_source", "Cited right doc"),
        ("latency_p50_ms", "p50"),
        ("latency_p95_ms", "p95"),
    ],
    "agent": [
        ("success_rate", "Success"),
        ("tool_selection_accuracy", "Tool choice"),
        ("approval_accuracy", "Approval gate"),
        ("fact_recall", "Fact recall"),
        ("grounded_rate", "Grounded"),
        ("avg_steps", "Avg steps"),
        ("latency_p50_ms", "p50"),
    ],
    "extraction": [
        ("field_accuracy", "Field accuracy"),
        ("document_exact_match", "Exact docs"),
        ("failures", "Failures"),
        ("latency_p50_ms", "p50"),
    ],
}


def _cell(key: str, value: Any) -> str:
    if value is None:
        return "n/a"
    if key.endswith("_ms"):
        return f"{value / 1000:.1f} s"
    if isinstance(value, float) and value <= 1 and not value.is_integer():
        return f"{value:.2f}"
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def _key(suite: str, run: dict[str, Any]) -> tuple[str, str, str]:
    """Retrieval does not depend on the chat model, so it is keyed by the embedding model."""
    model = run["embedding_model"] if suite == "retrieval" else run["chat_model"]
    return run["pack"], model, run["config"]["name"]


def render(paths: Sequence[Path]) -> str:
    runs = [json.loads(p.read_text(encoding="utf-8")) | {"file": p.name} for p in sorted(paths)]
    lines = []
    used: set[str] = set()
    for suite, columns in COLUMNS.items():
        latest = {_key(suite, r): r for r in runs if suite in r["suites"]}
        rows = [latest[k] for k in sorted(latest)]
        if not rows:
            continue
        used.update(r["file"] for r in rows)
        model = "Embedding model" if suite == "retrieval" else "Chat model"
        header = ["Pack", model, "Retrieval", "n", *[title for _, title in columns]]
        lines += [f"### {suite}", "", "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        for run in rows:
            metrics = run["suites"][suite]["metrics"]
            cells = [
                run["pack"],
                *_key(suite, run)[1:],
                str(metrics["n"]),
                *[_cell(key, metrics.get(key)) for key, _ in columns],
            ]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    lines.append("Source files: " + ", ".join(f"`{name}`" for name in sorted(used)))
    return "\n".join(lines) + "\n"
