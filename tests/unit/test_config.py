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


def test_empty_anonymous_role_means_unset() -> None:
    settings = Settings(_env_file=None, anonymous_role="")
    assert settings.anonymous_role is None
    assert settings.effective_anonymous_role == "approver"


def test_hosted_postgres_url_is_adapted_for_asyncpg_and_psycopg() -> None:
    from app.agent.checkpoint import psycopg_conninfo

    neon = "postgresql://u:p@ep-x.eu-central-1.aws.neon.tech/db?sslmode=require&channel_binding=require"
    url = Settings(_env_file=None, database_url=neon).database_url
    assert url == "postgresql+asyncpg://u:p@ep-x.eu-central-1.aws.neon.tech/db?ssl=require"
    assert (
        psycopg_conninfo(url)
        == "postgresql://u:p@ep-x.eu-central-1.aws.neon.tech/db?sslmode=require"
    )
    local = "postgresql+asyncpg://u:p@localhost:5433/db"
    assert Settings(_env_file=None, database_url=local).database_url == local


def test_empty_retention_keeps_everything() -> None:
    settings = Settings(_env_file=None, retention_runs_days="", retention_jobs_days="30")  # type: ignore[arg-type]
    assert (settings.retention_runs_days, settings.retention_jobs_days) == (None, 30)
