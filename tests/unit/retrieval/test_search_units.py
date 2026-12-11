import sys
import types
from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.errors import ValidationFailedError
from app.packs.loader import load_pack
from app.retrieval.filters import Range, SearchFilters
from app.retrieval.rerank import CrossEncoderReranker, RerankerUnavailableError
from app.retrieval.search import keyword_query_terms
from tests.conftest import FIXTURE_PACKS_DIR

DUMMY = load_pack(FIXTURE_PACKS_DIR / "dummy")


def test_keyword_terms_dedupe_lowercase_and_drop_single_chars() -> None:
    assert keyword_query_terms("What is a SEV1? a sev1, l'échéance!") == [
        "what",
        "is",
        "sev1",
        "échéance",
    ]
    assert keyword_query_terms("? !") == []


def test_filters_validate_against_pack() -> None:
    SearchFilters(fields={"topic": "x"}, document_types=["note"]).validate_for(DUMMY)
    with pytest.raises(ValidationFailedError, match="unknown filter fields"):
        SearchFilters(fields={"priority": 1}).validate_for(DUMMY)
    with pytest.raises(ValidationFailedError, match="unknown document types"):
        SearchFilters(document_types=["memo"]).validate_for(DUMMY)


def test_range_requires_a_bound() -> None:
    with pytest.raises(ValueError, match="gte and/or lte"):
        Range()


def test_filter_clauses_compile_to_jsonb_comparisons() -> None:
    filters = SearchFilters(
        document_types=["note"],
        fields={
            "a": "x",
            "b": [1, 2],
            "c": Range(gte="2026-01-01", lte="2026-12-31"),
            "d": True,
            "e": 1.5,
        },
    )
    sql = " AND ".join(str(c.compile(dialect=postgresql.dialect())) for c in filters.clauses())
    assert "documents.document_type IN" in sql
    assert "documents.extracted[" in sql
    assert sql.count("to_jsonb(CAST(") == 7


async def test_reranker_without_extra_reports_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(RerankerUnavailableError):
        await CrossEncoderReranker("m").score("q", ["p"])


async def test_reranker_scores_with_cross_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeCrossEncoder:
        def __init__(self, name: str, max_length: int) -> None:
            self.name = name

        def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
            return [float(len(p)) for _, p in pairs]

    module: Any = types.ModuleType("sentence_transformers")
    module.CrossEncoder = FakeCrossEncoder
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    reranker = CrossEncoderReranker("m")
    assert await reranker.score("q", ["ab", "abcd"]) == [2.0, 4.0]
    assert await reranker.score("q", []) == []
