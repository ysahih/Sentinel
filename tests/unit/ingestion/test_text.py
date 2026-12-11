from app.ingestion.text import count_tokens, detect_language, normalize, token_spans


def test_normalize_collapses_spaces_and_strips_controls() -> None:
    assert normalize("  a\u00a0\u00a0b\x07\t c \n\n d  ") == "a b c\n\nd"


def test_normalize_composes_unicode() -> None:
    assert normalize("été") == "été"


def test_token_count_and_spans_roundtrip() -> None:
    text = "Fail over: notifctl provider failover sms."
    spans = list(token_spans(text))
    assert count_tokens(text) == len(spans) == 8
    assert text[spans[0][0] : spans[0][1]] == "Fail"


def test_detect_language() -> None:
    assert detect_language("La consignation est obligatoire pour les machines") == "fr"
    assert detect_language("The pool is saturated and the alert fires") == "en"
    assert detect_language("12345 -- ##", default="fr") == "fr"
