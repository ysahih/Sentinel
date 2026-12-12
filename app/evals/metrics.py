"""Deterministic scoring helpers: no model judges another model's output."""

import math
import re
import unicodedata
from collections.abc import Sequence

_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _SPACES.sub(" ", stripped).strip()


def fact_hits(text: str, facts: Sequence[Sequence[str]]) -> list[bool]:
    """For each fact, whether any of its alternatives appears in the text."""
    haystack = normalize(text)
    return [any(normalize(alt) in haystack for alt in alternatives) for alternatives in facts]


def ratio(numerator: float, denominator: float) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return round(ordered[rank - 1], 1)


def same_value(expected: object, actual: object) -> bool:
    if isinstance(expected, str) and isinstance(actual, str):
        return normalize(expected) == normalize(actual)
    return expected == actual
