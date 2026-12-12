from datetime import date, datetime

import pytest

from app.alerts import _as_date, format_message, matches
from app.packs.manifest import MatchRule, ThresholdRule

MATCH = MatchRule(
    id="m", type="match", field="level", values=["SEV1", 2], severity="high", message="x"
)
THRESHOLD = ThresholdRule(
    id="t", type="threshold", field="score", min=3, severity="low", message="x"
)


def test_format_message_fills_missing_and_null_fields() -> None:
    assert format_message("{a} at {b} ({c})", {"a": "fire", "b": None}) == "fire at ? (?)"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("SEV1", True), ("sev1", True), (2, True), ("SEV3", False), (None, False)],
)
def test_match_rule(value: object, expected: bool) -> None:
    assert matches(MATCH, value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(3, True), (4.5, True), (2, False), ("5", False), (True, False), (None, False)],
)
def test_threshold_rule(value: object, expected: bool) -> None:
    assert matches(THRESHOLD, value) is expected


def test_as_date() -> None:
    assert _as_date("2026-03-04") == date(2026, 3, 4)
    assert _as_date("2026-03-04T10:00:00Z") == date(2026, 3, 4)
    assert _as_date(datetime(2026, 3, 4, 9)) == date(2026, 3, 4)
    assert _as_date(date(2026, 3, 4)) == date(2026, 3, 4)
    assert _as_date("March") is None
    assert _as_date(7) is None
