import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_read_prefixed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTINEL_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("SENTINEL_DATABASE_URL", "postgresql+asyncpg://a:b@h/d")
    s = Settings(_env_file=None)
    assert s.log_level == "DEBUG"
    assert s.database_url == "postgresql+asyncpg://a:b@h/d"


def test_database_url_hidden_from_repr() -> None:
    assert "secret" not in repr(Settings(database_url="postgresql+asyncpg://u:secret@h/d"))


def test_webhook_secret_empty_disables_and_short_is_rejected() -> None:
    assert Settings(_env_file=None, webhook_secret="").webhook_secret is None
    secret = Settings(_env_file=None, webhook_secret="x" * 16).webhook_secret
    assert secret is not None
    assert secret.get_secret_value() == "x" * 16
    with pytest.raises(ValidationError, match="16 characters"):
        Settings(_env_file=None, webhook_secret="short")
