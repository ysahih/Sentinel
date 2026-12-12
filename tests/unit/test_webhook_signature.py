import time

import pytest

from app.api.webhooks import sign, verify_signature
from app.core.errors import UnauthorizedError

SECRET = "s3cret"
BODY = b'{"a": 1}'


def test_valid_signature_passes() -> None:
    ts = str(int(time.time()))
    verify_signature(SECRET, ts, sign(SECRET, ts, BODY), BODY, tolerance_s=300)


@pytest.mark.parametrize(
    ("timestamp", "signature", "match"),
    [
        (None, "sha256=00", "missing"),
        ("123", None, "missing"),
        ("soon", "sha256=00", "Unix seconds"),
        (str(int(time.time()) - 301), None, "missing"),
        ("1", "sha256=00", "window"),
        (str(int(time.time())), "sha256=00", "invalid signature"),
    ],
)
def test_invalid_requests_are_refused(
    timestamp: str | None, signature: str | None, match: str
) -> None:
    with pytest.raises(UnauthorizedError, match=match):
        verify_signature(SECRET, timestamp, signature, BODY, tolerance_s=300)


def test_signature_covers_timestamp_and_body() -> None:
    ts = str(int(time.time()))
    good = sign(SECRET, ts, BODY)
    assert good.startswith("sha256=")
    assert sign(SECRET, ts, BODY + b" ") != good
    assert sign(SECRET, str(int(ts) + 1), BODY) != good
    assert sign("other", ts, BODY) != good
