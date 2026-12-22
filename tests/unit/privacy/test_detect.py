import pytest

from app.privacy.detect import find


def nir(number: str) -> str:
    digits = number.replace("2A", "19").replace("2B", "18")
    return f"{number}{97 - int(digits) % 97:02d}"


PARIS = nir("1850575116001")
CORSICA = nir("285052A004123")


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("Contact: lea.martin+qhse@example.co.uk.", "EMAIL", "lea.martin+qhse@example.co.uk"),
        ("Appelez le 06 12 34 56 78 demain", "PHONE", "06 12 34 56 78"),
        ("Tél. +33 (0)6.12.34.56.78", "PHONE", "+33 (0)6.12.34.56.78"),
        ("0033612345678", "PHONE", "0033612345678"),
        ("Call +44 20 7946 0958 now", "PHONE", "+44 20 7946 0958"),
        (
            "IBAN FR76 3000 6000 0112 3456 7890 189, merci",
            "IBAN",
            "FR76 3000 6000 0112 3456 7890 189",
        ),
        ("DE89370400440532013000", "IBAN", "DE89370400440532013000"),
        (f"N° SS {PARIS}", "NIR", PARIS),
        (f"N° SS {CORSICA}", "NIR", CORSICA),
        ("Card 4242 4242 4242 4242", "CARD", "4242 4242 4242 4242"),
        ("Amex 3782 822463 10005", "CARD", "3782 822463 10005"),
    ],
)
def test_finds(text: str, kind: str, value: str) -> None:
    assert [(m.kind, m.value) for m in find(text)] == [(kind, value)]


@pytest.mark.parametrize(
    "text",
    [
        "PM-2026-034 lasted 48 minutes on 2026-09-08",
        "pool_size=50 max_overflow=10, port 5432, p95 400 ms",
        "SLO 99.95 % sur 30 jours glissants",
        "build 20261214.0612, commit 254d44a7774b6a52",
        f"order {PARIS[:-2]}{(int(PARIS[-2:]) + 1) % 97:02d}",  # wrong key
        "FR76 3000 6000 0112 3456 7890 188",  # wrong check digits
        "4242 4242 4242 4243",  # fails Luhn
        "@app.get and user@localhost",
        "10.0.12.7:8000",
    ],
)
def test_ignores(text: str) -> None:
    assert find(text) == []


def test_one_number_has_one_canonical_form() -> None:
    spellings = "06 12 34 56 78, 06.12.34.56.78, +33612345678, +33 (0)6 12 34 56 78, 0033612345678"
    assert {m.canonical for m in find(spellings)} == {"+33612345678"}
    assert len(find(spellings)) == 5


def test_matches_are_ordered_and_do_not_overlap() -> None:
    text = f"{PARIS} a@example.com 06 12 34 56 78 FR7630006000011234567890189"
    matches = find(text)
    assert [m.kind for m in matches] == ["NIR", "EMAIL", "PHONE", "IBAN"]
    assert all(text[m.start : m.end] == m.value for m in matches)
