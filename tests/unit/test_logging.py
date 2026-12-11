import json
import logging

from app.core.logging import JsonFormatter


def test_json_formatter_includes_extra_fields() -> None:
    record = logging.LogRecord("sentinel", logging.INFO, __file__, 1, "hello %s", ("x",), None)
    record.request_id = "abc"
    out = json.loads(JsonFormatter().format(record))
    assert out["msg"] == "hello x"
    assert out["level"] == "INFO"
    assert out["request_id"] == "abc"


def test_json_formatter_serialises_exceptions() -> None:
    try:
        raise ValueError("bad")
    except ValueError:
        import sys

        record = logging.LogRecord("s", logging.ERROR, __file__, 1, "x", (), sys.exc_info())
    out = json.loads(JsonFormatter().format(record))
    assert "ValueError: bad" in out["exc"]
