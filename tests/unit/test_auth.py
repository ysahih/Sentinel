import json

import pytest
from pydantic import ValidationError

from app.cli import main
from app.core.auth import (
    ApiToken,
    ForbiddenError,
    Principal,
    RateLimitedError,
    RateLimiter,
    authenticate,
    hash_token,
)
from app.core.config import Settings
from app.core.errors import UnauthorizedError

TOKENS = [
    ApiToken(name="ana", role="approver", sha256=hash_token("ana-secret")),
    ApiToken(name="bot", role="viewer", sha256=hash_token("bot-secret")),
]


def test_valid_token_resolves_its_principal() -> None:
    assert authenticate(TOKENS, None, "Bearer ana-secret") == Principal("ana", "approver", True)
    assert authenticate(TOKENS, "viewer", "bearer bot-secret").name == "bot"


@pytest.mark.parametrize(
    ("header", "message"),
    [
        ("Bearer wrong", "unknown or revoked"),
        ("Basic YW5hOng=", "Bearer"),
        ("Bearer", "Bearer"),
    ],
)
def test_bad_credentials_are_refused_even_with_anonymous_access(header: str, message: str) -> None:
    with pytest.raises(UnauthorizedError, match=message):
        authenticate(TOKENS, "viewer", header)


def test_anonymous_access() -> None:
    assert authenticate(TOKENS, "viewer", None) == Principal("anonymous", "viewer", False)
    with pytest.raises(UnauthorizedError, match="required"):
        authenticate(TOKENS, None, None)


def test_roles_are_ordered() -> None:
    Principal("a", "approver", True).require("operator")
    Principal("o", "operator", True).require("viewer")
    with pytest.raises(ForbiddenError, match="needs the approver role; o is operator"):
        Principal("o", "operator", True).require("approver")


def test_token_must_be_a_sha256_hex_digest() -> None:
    with pytest.raises(ValidationError):
        ApiToken(name="x", role="viewer", sha256="plaintext")


def test_rate_limiter_sliding_window() -> None:
    limiter = RateLimiter(per_minute=2)
    limiter.check("k", now=0.0)
    limiter.check("k", now=10.0)
    limiter.check("other", now=10.0)
    with pytest.raises(RateLimitedError) as exc:
        limiter.check("k", now=20.0)
    assert exc.value.retry_after == 41
    limiter.check("k", now=60.0)  # the first hit has left the window


def test_rate_limiter_disabled_at_zero() -> None:
    limiter = RateLimiter(per_minute=0)
    for _ in range(100):
        limiter.check("k")


def test_tokens_parse_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = [{"name": "ana", "role": "approver", "sha256": hash_token("t")}]
    monkeypatch.setenv("SENTINEL_API_TOKENS", json.dumps(raw))
    settings = Settings(_env_file=None)
    assert settings.api_tokens[0].name == "ana"
    assert settings.effective_anonymous_role is None
    assert hash_token("t") not in repr(settings)


def test_anonymous_role_defaults() -> None:
    assert Settings(_env_file=None).effective_anonymous_role == "approver"
    assert Settings(_env_file=None, anonymous_role="viewer").effective_anonymous_role == "viewer"
    assert Settings(_env_file=None, anonymous_role="none").effective_anonymous_role is None


def test_prod_refuses_to_start_without_access_control() -> None:
    with pytest.raises(ValidationError, match="SENTINEL_API_TOKENS"):
        Settings(_env_file=None, env="prod")
    assert Settings(_env_file=None, env="prod", api_tokens=TOKENS).api_tokens == TOKENS
    assert Settings(_env_file=None, env="prod", anonymous_role="viewer").anonymous_role == "viewer"


def test_new_token_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("sys.argv", ["sentinel", "new-token", "ana", "approver"])
    main()
    token_line, entry_line = capsys.readouterr().out.splitlines()
    token = token_line.rsplit(": ", 1)[1]
    entry = ApiToken.model_validate_json(entry_line.split(": ", 1)[1])
    assert entry.name == "ana"
    assert entry.role == "approver"
    assert authenticate([entry], None, f"Bearer {token}").name == "ana"
