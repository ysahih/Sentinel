from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    llm_provider: Literal["ollama"] = "ollama"
    chat_model: str = "qwen2.5:7b-instruct"
    embedding_provider: Literal["ollama", "hash"] = "ollama"
    embedding_model: str = "bge-m3"
    embedding_dim: int = 1024
    ollama_url: str = "http://localhost:11434"
    llm_timeout_s: float = 180.0
    llm_max_concurrency: int = 2
    llm_requests_per_minute: int | None = None

    chunk_max_tokens: int = Field(default=350, ge=50)
    chunk_overlap_ratio: float = Field(default=0.12, ge=0.0, le=0.5)
    max_upload_mb: float = Field(default=10.0, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
