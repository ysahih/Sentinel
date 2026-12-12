import json
from pathlib import Path

from app.evals.metrics import fact_hits, normalize, percentile, ratio, same_value
from app.evals.report import render


def test_normalize_and_fact_hits() -> None:
    assert normalize("  Délai de  24 H ") == "delai de 24 h"
    text = "La clé d'API avait expiré ; budget 21.6 minutes."
    assert fact_hits(text, [["cle"], ["expir"], ["21,6", "21.6"], ["99.9"]]) == [
        True,
        True,
        True,
        False,
    ]


def test_ratio_percentile_same_value() -> None:
    assert ratio(1, 3) == 0.3333
    assert ratio(1, 0) is None
    assert percentile([], 50) is None
    assert percentile([5.0, 1.0, 3.0, 2.0, 4.0], 50) == 3.0
    assert percentile([5.0, 1.0, 3.0, 2.0, 4.0], 95) == 5.0
    assert same_value("Payments-Gateway", "payments-gateway")
    assert same_value(3, 3)
    assert not same_value(3, "3")


def test_render_tables(tmp_path: Path) -> None:
    result = {
        "pack": "p",
        "chat_model": "ollama/m",
        "embedding_model": "bge-m3",
        "config": {"name": "hybrid-k8"},
        "suites": {
            "retrieval": {"metrics": {"n": 2, "recall_at_k": 0.5}},
            "qa": {
                "metrics": {
                    "n": 2,
                    "accuracy": 0.5,
                    "latency_p50_ms": 1200.0,
                    "refusal_accuracy": None,
                }
            },
            "extraction": {"metrics": {"n": 1, "field_accuracy": 1.0, "failures": 0}},
        },
    }
    old = tmp_path / "a.json"
    old.write_text(json.dumps(result | {"chat_model": "ollama/other"}))
    new = tmp_path / "r.json"
    new.write_text(json.dumps(result))
    out = render([new, old])
    assert "### qa" in out
    assert "| p | ollama/m | hybrid-k8 | 2 | 0.50 |" in out
    assert "| p | ollama/other | hybrid-k8 | 2 | 0.50 |" in out
    assert out.count("| p | bge-m3 | hybrid-k8 |") == 1
    assert "1.2 s" in out
    assert "n/a" in out
    assert "| p | ollama/m | hybrid-k8 | 1 | 1.0 | n/a | 0 |" in out
    assert "### agent" not in out
    assert "`r.json`" in out
