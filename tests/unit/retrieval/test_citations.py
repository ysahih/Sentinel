import pytest

from app.retrieval.citations import normalize_for_match, quote_in_source

SOURCE = (
    "Les points d’ancrage sont contrôlés par un organisme compétent "
    "tous les 24 mois ; les dates de contrôle sont consignées dans le registre.\n\n"
    "Revert the configuration change: `cfgctl rollback pgw-config` — takes 3 minutes."
)


@pytest.mark.parametrize(
    "quote",
    [
        "Les points d'ancrage sont contrôlés par un organisme compétent",
        "LES POINTS D’ANCRAGE   sont contrôlés",
        '"tous les 24 mois"',
        "Les points d'ancrage ... tous les 24 mois",
        "Les points d'ancrage … consignées dans le registre",
        "cfgctl rollback pgw-config - takes 3 minutes",
    ],
)
def test_valid_quotes(quote: str) -> None:
    assert quote_in_source(quote, SOURCE)


@pytest.mark.parametrize(
    "quote",
    [
        "tous les 12 mois",
        "registre ... Les points d'ancrage",
        "24 mois",
        "",
        "...",
    ],
)
def test_invalid_quotes(quote: str) -> None:
    assert not quote_in_source(quote, SOURCE)


def test_normalize_for_match() -> None:
    assert normalize_for_match("  «A»—**b**\n`c` ") == '"a"-b c'
