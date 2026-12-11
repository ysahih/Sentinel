import json

from app.retrieval.json_stream import JsonStringFieldStream


def _feed_all(text: str, size: int) -> str:
    stream = JsonStringFieldStream("answer")
    return "".join(stream.feed(text[i : i + size]) for i in range(0, len(text), size))


def test_decodes_field_across_any_chunking() -> None:
    value = 'L\'échéance "J+30" \\ ok\nfin — [S1]'
    payload = json.dumps({"answer": value, "found": True, "citations": []})
    for size in (1, 2, 3, 7, 50):
        assert _feed_all(payload, size) == value


def test_unicode_escapes() -> None:
    payload = json.dumps({"answer": "café —"}, ensure_ascii=True)
    assert _feed_all(payload, 1) == "café —"


def test_field_not_first_and_stops_at_end() -> None:
    stream = JsonStringFieldStream("answer")
    assert stream.feed('{"found": true, "ans') == ""
    assert stream.feed('wer": "hi') == "hi"
    assert stream.feed('", "x": "ignored"}') == ""
    assert stream.done
    assert stream.feed("more") == ""
