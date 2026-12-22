from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

from app.core.auth import ApiToken, Role


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SENTINEL_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: str = Field(
        default="postgresql+asyncpg://sentinel:sentinel@localhost:5433/sentinel",
        repr=False,
    )
    db_pool_size: int = 5
    packs_dirs: list[Path] = Field(default_factory=lambda: [Path("packs")])

    llm_provider: Literal["ollama", "gemini"] = "ollama"
    chat_model: str = "qwen2.5:7b-instruct"
    embedding_provider: Literal["ollama", "gemini", "hash"] = "ollama"
    embedding_model: str = "bge-m3"
    embedding_dim: int = 1024
    ollama_url: str = "http://localhost:11434"
    ollama_num_ctx: int = Field(default=8192, ge=2048, le=131072)
    ollama_num_predict: int = Field(default=2048, ge=64)
    llm_timeout_s: float = 180.0
    llm_max_concurrency: int = 2
    llm_requests_per_minute: int | None = None
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_requests_per_minute: int = 10
    gemini_embedding_requests_per_minute: int = 60

    retrieval_mode: Literal["hybrid", "vector", "keyword"] = "hybrid"
    retrieval_top_k: int = Field(default=8, ge=1, le=50)
    retrieval_candidates: int = Field(default=40, ge=1, le=200)
    rerank_enabled: bool = False
    rerank_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"

    chunk_max_tokens: int = Field(default=350, ge=50)
    chunk_overlap_ratio: float = Field(default=0.12, ge=0.0, le=0.5)
    max_upload_mb: float = Field(default=10.0, gt=0)

    agent_max_steps: int = Field(default=8, ge=1, le=30)
    agent_tool_timeout_s: float = Field(default=240.0, gt=0)
    agent_run_timeout_s: float = Field(default=1200.0, gt=0)
    agent_checkpointer: Literal["postgres", "memory"] = "postgres"

    api_tokens: list[ApiToken] = Field(default_factory=list, repr=False)
    anonymous_role: Role | Literal["none"] | None = None
    rate_limit_per_minute: int = Field(default=30, ge=0)

    privacy_masking: Literal["auto", "always", "never"] = "auto"
    retention_runs_days: int | None = Field(default=None, ge=1)
    retention_jobs_days: int | None = Field(default=None, ge=1)

    webhook_secret: SecretStr | None = Field(default=None, repr=False)
    webhook_tolerance_s: int = Field(default=300, ge=1)

    worker_embedded: bool = False
    worker_concurrency: int = Field(default=1, ge=1, le=16)
    worker_poll_interval_s: float = Field(default=1.0, gt=0)
    worker_lease_s: float = Field(default=900.0, gt=0)
    worker_max_attempts: int = Field(default=3, ge=1, le=20)
    worker_backoff_s: float = Field(default=10.0, ge=0)
    watch_dir: Path | None = None
    watch_interval_s: float = Field(default=2.0, gt=0)

    web_dist_dir: Path = Path("web/dist")

    mcp_http_enabled: bool = True
    mcp_allowed_hosts: list[str] = Field(
        default_factory=lambda: ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]:*"]
    )
    mcp_allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    )

    @field_validator("database_url")
    @classmethod
    def _database_url(cls, value: str) -> str:
        """Accept a plain libpq URL as hosted Postgres providers print it.

        ``postgresql://…?sslmode=require&channel_binding=require`` becomes
        ``postgresql+asyncpg://…?ssl=require``: asyncpg names the TLS option ``ssl`` and has no
        ``channel_binding`` option.
        """
        url = make_url(value)
        if url.drivername in ("postgres", "postgresql"):
            url = url.set(drivername="postgresql+asyncpg")
        if url.drivername != "postgresql+asyncpg":
            return value
        query = dict(url.query)
        if "sslmode" in query:
            query.setdefault("ssl", query.pop("sslmode"))
        query.pop("channel_binding", None)
        return url.set(query=query).render_as_string(hide_password=False)

    @field_validator("anonymous_role", mode="before")
    @classmethod
    def _anonymous_role(cls, value: object) -> object:
        """An empty value, as Docker Compose passes an unset variable, means not set."""
        return None if value == "" else value

    @field_validator("retention_runs_days", "retention_jobs_days", mode="before")
    @classmethod
    def _retention(cls, value: object) -> object:
        """An empty value keeps the data until it is erased."""
        return None if value == "" else value

    @field_validator("webhook_secret", mode="before")
    @classmethod
    def _webhook_secret(cls, value: object) -> object:
        """An empty value disables webhooks; a set one must be long enough to resist guessing."""
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if raw is None or raw == "":
            return None
        if isinstance(raw, str) and len(raw) < 16:
            raise ValueError("webhook_secret must be at least 16 characters")
        return value

    @model_validator(mode="after")
    def _prod_needs_access_control(self) -> "Settings":
        if self.env == "prod" and not self.api_tokens and self.anonymous_role is None:
            raise ValueError(
                "in prod, set SENTINEL_API_TOKENS or choose SENTINEL_ANONYMOUS_ROLE explicitly"
            )
        return self

    @property
    def effective_anonymous_role(self) -> Role | None:
        """Without tokens (local development) anonymous callers have every role."""
        if self.anonymous_role == "none":
            return None
        if self.anonymous_role is not None:
            return self.anonymous_role
        return None if self.api_tokens else "approver"


@lru_cache
def get_settings() -> Settings:
    return Settings()
