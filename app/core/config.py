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


@lru_cache
def get_settings() -> Settings:
    return Settings()
