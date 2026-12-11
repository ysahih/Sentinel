import re
from datetime import date, timedelta

_QUARTER = re.compile(r"^(\d{4})-?Q([1-4])$", re.IGNORECASE)
_MONTH = re.compile(r"^(\d{4})-(\d{2})$")
_YEAR = re.compile(r"^(\d{4})$")
_RANGE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s*(?:\.\.|/|to)\s*(\d{4}-\d{2}-\d{2})$")
_LAST = re.compile(r"^last[ _-]?(\d+)[ _-]?(days?|months?)$", re.IGNORECASE)


class PeriodError(ValueError):
    pass


def parse_period(text: str | None, *, today: date) -> tuple[date, date] | None:
    """Parse '2026', '2026-10', '2026-Q3', 'last 90 days', 'last 3 months' or 'A..B' (ISO dates).

    Returns an inclusive (start, end) date range, or None for an empty value.
    """
    if text is None or not text.strip():
        return None
    value = text.strip()
    if m := _MONTH.match(value):
        year, month = int(m.group(1)), int(m.group(2))
        if not 1 <= month <= 12:
            raise PeriodError(f"invalid month in {text!r}")
        return date(year, month, 1), _month_end(year, month)
    if m := _QUARTER.match(value):
        year, quarter = int(m.group(1)), int(m.group(2))
        first = 3 * quarter - 2
        return date(year, first, 1), _month_end(year, first + 2)
    if m := _YEAR.match(value):
        year = int(m.group(1))
        return date(year, 1, 1), date(year, 12, 31)
    if m := _RANGE.match(value):
        start, end = date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))
        if end < start:
            raise PeriodError(f"period end before start in {text!r}")
        return start, end
    if m := _LAST.match(value):
        count, unit = int(m.group(1)), m.group(2).lower()
        days = count if unit.startswith("day") else count * 30
        return today - timedelta(days=days), today
    raise PeriodError(
        f"unrecognised period {text!r}; use YYYY, YYYY-MM, YYYY-Qn, 'last N days' or A..B"
    )


def months_between(start: date, end: date) -> list[tuple[int, int]]:
    months = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def _month_end(year: int, month: int) -> date:
    first_next = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return first_next - timedelta(days=1)
