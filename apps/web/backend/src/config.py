from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SYNCore_", env_file=".env", extra="ignore")

    data_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[4] / ".var" / "agent")
    database_url: str | None = None
    runtime: str = "octop"
    web_origin: str = "http://127.0.0.1:5173"
    event_buffer_size: int = 2048
    stream_delay: float = 0.025

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'workbench.db').as_posix()}"

    openai_api_key: str | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    openai_base_url: str = Field(default="https://api.deepseek.com", validation_alias="OPENAI_BASE_URL")
    openai_model: str = Field(default="deepseek-chat", validation_alias="OPENAI_MODEL_NAME")


@lru_cache
def get_settings() -> Settings:
    return Settings()
