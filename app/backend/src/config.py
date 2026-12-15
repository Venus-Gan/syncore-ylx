from __future__ import annotations

import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SYNCore_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    data_dir: Path = Field(default_factory=lambda: Path.home() / ".syncore-ylx")
    workspace_dir: Path = Field(default_factory=lambda: Path.home() / "syncore-workspace")
    database_url: str | None = None
    # 显式 Host manifest；未配置时保持无 grant 的 legacy 执行配置。
    toolchain_manifest: Path | None = None
    runtime: str = "octop"
    bind_host: str = "127.0.0.1"
    web_origin: str = "http://127.0.0.1:5173"
    web_dist: Path | None = None
    max_request_body_bytes: int = Field(default=1024 * 1024, gt=0)
    request_timeout_seconds: float = Field(default=60.0, gt=0)
    ask_expert_timeout_seconds: float = Field(default=300.0, gt=0)
    rate_limit_requests: int = Field(default=240, gt=0)
    rate_limit_window_seconds: float = Field(default=60.0, gt=0)
    event_buffer_size: int = 2048
    environment: Literal["development", "production"] = "production"
    secret_store: Literal["auto", "keychain", "file", "env"] = "auto"
    stream_delay: float = 0.025
    log_level: str = "INFO"
    # 只用于在恢复出来的 0017 E0 副本上执行 pre-contract API/浏览器验收；
    # 普通启动绝不读取该开关，也绝不会因此应用 0018。
    h2_precontract_acceptance: bool = False

    # Langfuse 是可选观测后端；默认关闭，本地 JSONL 审计不依赖它。
    langfuse_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("LANGFUSE_ENABLED", "SYNCore_LANGFUSE_ENABLED"),
    )
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com",
        validation_alias=AliasChoices("LANGFUSE_HOST", "SYNCore_LANGFUSE_HOST"),
    )
    langfuse_public_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LANGFUSE_PUBLIC_KEY", "SYNCore_LANGFUSE_PUBLIC_KEY"),
    )
    langfuse_public_key_ref: str | None = None
    langfuse_secret_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LANGFUSE_SECRET_KEY", "SYNCore_LANGFUSE_SECRET_KEY"),
    )
    langfuse_secret_key_ref: str = "langfuse_secret_key"

    @field_validator("bind_host")
    @classmethod
    def validate_loopback_bind(cls, value: str) -> str:
        host = value.strip().strip("[]").lower()
        if host == "localhost":
            return value
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError("bind_host 必须是回环地址或 localhost") from exc
        if not address.is_loopback:
            raise ValueError("bind_host 必须是回环地址或 localhost")
        return value

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'workbench.db').as_posix()}"

    @property
    def resolved_database_path(self) -> Path | None:
        if self.database_url and not self.database_url.startswith("sqlite:///"):
            return None
        if self.database_url:
            return Path(self.database_url.removeprefix("sqlite:///"))
        return self.data_dir / "workbench.db"

    def ensure_data_dir(self) -> Path:
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.data_dir, 0o700)
        return self.data_dir

    def secure_database_file(self) -> None:
        path = self.resolved_database_path
        if path is not None and path.exists():
            os.chmod(path, 0o600)

    openai_api_key: str | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    openai_base_url: str = Field(default="https://api.deepseek.com", validation_alias="OPENAI_BASE_URL")
    openai_model: str = Field(default="deepseek-chat", validation_alias="OPENAI_MODEL_NAME")


@lru_cache
def get_settings() -> Settings:
    return Settings()
