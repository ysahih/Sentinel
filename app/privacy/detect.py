"""Finds identifiers of people in French and English text.

Only identifiers with a recognisable shape are detected, and where a format carries a check
digit it must be right: a 15-digit order number is not a social security number. Names and
postal addresses have no such shape and are not detected.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

Kind = Literal["EMAIL", "IBAN", "NIR", "CARD", "PHONE"]
_SEPARATORS = re.compile(r"[\s\u00a0\u202f.\-()/]+")


@dataclass(frozen=True)
class Match:
    kind: Kind
    start: int
    end: int
    value: str
    """The text as written."""
    canonical: str
    """The same for every way of writing one identifier."""


def _compact(value: str) -> str:
    return _SEPARATORS.sub("", value).upper()


def _iban(value: str) -> str | None:
    compact = _compact(value)
    if not 15 <= len(compact) <= 34:
        return None
    digits = "".join(str(int(c, 36)) for c in compact[4:] + compact[:4])
    return compact if int(digits) % 97 == 1 else None


def _nir(value: str) -> str | None:
    """French social security number: 13 characters and a key, 97 minus the number modulo 97."""
    compact = _compact(value)
    # Corsican departments 2A and 2B count as 19 and 18 in the key.
    number = compact[:13].replace("2A", "19").replace("2B", "18")
    if not number.isdigit() or 97 - int(number) % 97 != int(compact[13:]):
        return None
    return compact


def _card(value: str) -> str | None:
    compact = _compact(value)
    total = 0
    for i, digit in enumerate(reversed(compact)):
        n = int(digit) * (1 + i % 2)
        total += n - 9 if n > 9 else n
    return compact if total % 10 == 0 else None


def _phone(value: str) -> str:
    """``06 12…``, ``+33 6 12…``, ``+33 (0)6 12…`` and ``0033 6 12…`` are one number."""
    compact = _compact(value)
    if compact.startswith("00"):
        compact = "+" + compact[2:]
    if compact.startswith("+330"):
        compact = "+33" + compact[4:]
    if compact.startswith("0"):
        compact = "+33" + compact[1:]
    return compact


_GAP = r"[ \u00a0\u202f.\-]?"
# In order of precedence: an identifier found by one pattern is not looked at by the next.
_PATTERNS: tuple[tuple[Kind, re.Pattern[str], Callable[[str], str | None]], ...] = (
    (
        "EMAIL",
        re.compile(r"(?<![\w.+\-])[\w.+\-]+@(?:[^\W_](?:[\w\-]*[^\W_])?\.)+[^\W\d_]{2,}(?![\w\-])"),
        str.casefold,
    ),
    (
        "IBAN",
        re.compile(
            rf"\b[A-Z]{{2}}\d{{2}}(?:{_GAP}[A-Z0-9]{{4}}){{2,7}}(?:{_GAP}[A-Z0-9]{{1,3}})?\b"
        ),
        _iban,
    ),
    (
        "NIR",
        re.compile(
            rf"(?<!\d)[12]{_GAP}\d{{2}}{_GAP}\d{{2}}{_GAP}(?:\d{{2}}|2[AB]){_GAP}\d{{3}}{_GAP}"
            rf"\d{{3}}{_GAP}\d{{2}}(?!\d)"
        ),
        _nir,
    ),
    (
        "CARD",
        re.compile(
            rf"(?<!\d)(?:(?:4\d{{3}}|5[1-5]\d{{2}}|2[2-7]\d{{2}})(?:{_GAP}\d{{4}}){{3}}"
            rf"|3[47]\d{{2}}{_GAP}\d{{6}}{_GAP}\d{{5}})(?!\d)"
        ),
        _card,
    ),
    (
        "PHONE",
        re.compile(
            rf"(?<![\d+])(?:(?:\+|00)33{_GAP}(?:\(0\){_GAP})?|0)[1-9](?:{_GAP}\d{{2}}){{4}}(?!\d)"
            rf"|(?<![\d+])\+(?!33)[1-9]\d{{0,2}}(?:{_GAP}\d{{2,4}}){{3,4}}(?!\d)"
        ),
        _phone,
    ),
)


def find(text: str) -> list[Match]:
    """Identifiers in ``text``, in order and without overlaps."""
    found: list[Match] = []
    for kind, pattern, canonical in _PATTERNS:
        for m in pattern.finditer(text):
            value = canonical(m.group())
            if value is None or any(f.start < m.end() and m.start() < f.end for f in found):
                continue
            found.append(Match(kind, m.start(), m.end(), m.group(), value))
    return sorted(found, key=lambda f: f.start)
