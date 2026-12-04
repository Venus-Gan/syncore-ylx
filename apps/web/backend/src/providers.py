from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse, urlsplit, urlunsplit

import httpx
import yaml

from errors import ConflictError, NotFoundError, ValidationError

PROTOCOLS = ("openai-chat", "openai-responses", "anthropic-messages")
MAX_DISCOVERY_BYTES = 2 * 1024 * 1024
DISCOVERY_TIMEOUT = 10.0
DEFAULT_CONTEXT_WINDOW = 512 * 1024
DEFAULT_MAX_OUTPUT_TOKENS = 128 * 1024


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _atomic_write(path: Path, payload: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)
    os.chmod(path, 0o600)


def _validate_url(value: str) -> str:
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValidationError("provider_url_invalid", "Base URL 必须是 http 或 https 地址")
    if parsed.username or parsed.password:
        raise ValidationError("provider_url_invalid", "Base URL 不能包含用户名或密码")
    return value.strip().rstrip("/")


def _normalize_base_url(value: str, protocol: str) -> str:
    """Append /v1 only for OpenAI-compatible APIs with an empty path."""
    validated = _validate_url(value)
    if protocol not in {"openai-chat", "openai-responses"}:
        return validated
    parsed = urlsplit(validated)
    if parsed.path in {"", "/"}:
        return urlunsplit((parsed.scheme, parsed.netloc, "/v1", parsed.query, parsed.fragment))
    return validated


@dataclass
class ProviderModel:
    id: str
    display_name: str = ""
    context_window: int = 0
    max_output_tokens: int = 0
    input_modalities: list[str] = field(default_factory=lambda: ["text"])
    thinking: bool | None = None
    metadata_source: str = "manual"
    fetched_at: str | None = None

    def __post_init__(self) -> None:
        self.id = self.id.strip()
        if not self.id:
            raise ValidationError("provider_model_invalid", "模型 ID 不能为空")
        self.display_name = (self.display_name or self.id).strip()
        if self.context_window < 0 or self.max_output_tokens < 0:
            raise ValidationError("provider_model_invalid", "模型 token 限额不能为负数")
        if self.context_window == 0:
            self.context_window = DEFAULT_CONTEXT_WINDOW
        if self.max_output_tokens == 0:
            self.max_output_tokens = DEFAULT_MAX_OUTPUT_TOKENS
        if not self.input_modalities:
            raise ValidationError("provider_model_invalid", "模型必须至少声明一种输入模态")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ProviderModel:
        return cls(
            id=str(data.get("id", "")),
            display_name=str(data.get("display_name", "")),
            context_window=int(data.get("context_window") or 0),
            max_output_tokens=int(data.get("max_output_tokens") or 0),
            input_modalities=[str(item) for item in data.get("input_modalities") or ["text"]],
            thinking=data.get("thinking"),
            metadata_source=str(data.get("metadata_source", "manual")),
            fetched_at=data.get("fetched_at"),
        )


@dataclass
class ProviderRecord:
    id: str
    name: str
    protocol: str
    base_url: str
    models_path: str | None = None
    default_headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    models: list[ProviderModel] = field(default_factory=list)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", self.id):
            raise ValidationError("provider_id_invalid", "Provider ID 只能使用小写字母、数字、点、下划线和连字符")
        if not self.name.strip():
            raise ValidationError("provider_name_invalid", "Provider 名称不能为空")
        if self.protocol not in PROTOCOLS:
            raise ValidationError("provider_protocol_invalid", "不支持的 Provider 协议")
        self.base_url = _normalize_base_url(self.base_url, self.protocol)
        if self.models_path is not None:
            self.models_path = self.models_path.strip() or None
            if self.models_path and not self.models_path.startswith("/"):
                raise ValidationError("provider_models_path_invalid", "模型列表路径必须以 / 开头")

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["models"] = [model.to_dict() for model in self.models]
        return payload

    @classmethod
    def from_dict(cls, data: dict) -> ProviderRecord:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            protocol=str(data["protocol"]),
            base_url=str(data["base_url"]),
            models_path=data.get("models_path"),
            default_headers={str(k): str(v) for k, v in (data.get("default_headers") or {}).items()},
            enabled=bool(data.get("enabled", True)),
            models=[ProviderModel.from_dict(item) for item in data.get("models") or []],
            created_at=str(data.get("created_at") or _now()),
            updated_at=str(data.get("updated_at") or _now()),
        )


PRESETS = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "protocol": "openai-chat",
        "base_url": "https://api.deepseek.com",
        "models_path": "/models",
    },
    {
        "id": "openai-chat",
        "name": "OpenAI Chat Completions",
        "protocol": "openai-chat",
        "base_url": "https://api.openai.com/v1",
        "models_path": "/models",
    },
    {
        "id": "openai-responses",
        "name": "OpenAI Responses",
        "protocol": "openai-responses",
        "base_url": "https://api.openai.com/v1",
        "models_path": "/models",
    },
    {
        "id": "anthropic",
        "name": "Anthropic Messages",
        "protocol": "anthropic-messages",
        "base_url": "https://api.anthropic.com",
        "models_path": "/v1/models",
    },
]


def _credential_preview(secret: str) -> str:
    if len(secret) <= 8:
        return "已保存"
    return "…" + secret[-4:]


class CredentialStore:
    """本地凭据引用存储；值不进入 Provider 配置、DTO 或日志。"""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "credentials.json"

    def _read(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return {str(k): str(v) for k, v in payload.items()} if isinstance(payload, dict) else {}

    def get(self, provider_id: str) -> str | None:
        return self._read().get(provider_id)

    def has(self, provider_id: str) -> bool:
        return bool(self._read().get(provider_id))

    def preview(self, provider_id: str) -> str | None:
        secret = self.get(provider_id)
        return _credential_preview(secret) if secret else None

    def set(self, provider_id: str, secret: str) -> None:
        payload = self._read()
        payload[provider_id] = secret.strip()
        _atomic_write(self.path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    def delete(self, provider_id: str) -> None:
        payload = self._read()
        if provider_id in payload:
            payload.pop(provider_id)
            _atomic_write(self.path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


class ProviderService:
    """Provider 配置仓储、模型发现与专家绑定校验。"""

    def __init__(self, data_dir: Path, credentials: CredentialStore | None = None):
        self.data_dir = data_dir.resolve()
        self.path = self.data_dir / "providers.yaml"
        self.credentials = credentials or CredentialStore(self.data_dir)

    def presets(self) -> list[dict]:
        return [dict(item) for item in PRESETS]

    def _load(self) -> list[ProviderRecord]:
        if not self.path.exists():
            return []
        try:
            payload = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ValidationError("providers_config_invalid", "providers.yaml 无法读取") from exc
        items = payload.get("providers") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []
        return [ProviderRecord.from_dict(item) for item in items if isinstance(item, dict)]

    def _save(self, providers: list[ProviderRecord]) -> None:
        body = yaml.safe_dump(
            {"providers": [provider.to_dict() for provider in providers]},
            allow_unicode=True,
            sort_keys=False,
        )
        _atomic_write(self.path, body)

    def list(self) -> list[ProviderRecord]:
        return self._load()

    def get(self, provider_id: str) -> ProviderRecord:
        for provider in self._load():
            if provider.id == provider_id:
                return provider
        raise NotFoundError("provider_not_found", "Provider 不存在")

    def create(self, record: ProviderRecord, credential: str | None = None) -> ProviderRecord:
        providers = self._load()
        if any(item.id == record.id for item in providers):
            raise ConflictError("provider_exists", "Provider ID 已存在")
        providers.append(record)
        self._save(providers)
        if credential:
            self.credentials.set(record.id, credential)
        return record

    def update(self, provider_id: str, patch: dict) -> ProviderRecord:
        providers = self._load()
        for index, provider in enumerate(providers):
            if provider.id != provider_id:
                continue
            data = provider.to_dict()
            for key, value in patch.items():
                if key in data and (key == "models_path" or value is not None):
                    data[key] = value
            if "models" in patch and patch["models"] is not None:
                data["models"] = [
                    item if isinstance(item, dict) else item.to_dict() for item in patch["models"]
                ]
            data["updated_at"] = _now()
            updated = ProviderRecord.from_dict(data)
            providers[index] = updated
            self._save(providers)
            return updated
        raise NotFoundError("provider_not_found", "Provider 不存在")

    def delete(self, provider_id: str) -> None:
        providers = self._load()
        remaining = [item for item in providers if item.id != provider_id]
        if len(remaining) == len(providers):
            raise NotFoundError("provider_not_found", "Provider 不存在")
        self._save(remaining)
        self.credentials.delete(provider_id)

    def validate_binding(self, provider_id: str | None, model_id: str | None) -> None:
        if provider_id is None:
            return
        provider = self.get(provider_id)
        if not provider.enabled:
            raise ValidationError("provider_disabled", "Provider 已停用")
        if model_id is None or not any(model.id == model_id for model in provider.models):
            raise ValidationError("model_not_found", "Provider 中没有该模型")

    @staticmethod
    def _models_url(provider: ProviderRecord) -> str:
        if provider.models_path:
            return provider.base_url + provider.models_path
        if provider.protocol == "anthropic-messages":
            return provider.base_url + "/v1/models"
        return provider.base_url + "/models"

    @staticmethod
    def _discovery_headers(provider: ProviderRecord, api_key: str | None) -> dict[str, str]:
        headers = dict(provider.default_headers)
        if provider.protocol == "anthropic-messages":
            headers.setdefault("anthropic-version", "2023-06-01")
            if api_key:
                headers["x-api-key"] = api_key
        elif api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    async def discover(
        self,
        *,
        provider_id: str | None,
        protocol: str,
        base_url: str,
        models_path: str | None,
        default_headers: dict[str, str],
        api_key: str | None,
    ) -> tuple[list[dict], str | None]:
        provider = ProviderRecord(
            id=provider_id or "draft",
            name="draft",
            protocol=protocol,
            base_url=base_url,
            models_path=models_path,
            default_headers=default_headers,
        )
        secret = api_key or (self.credentials.get(provider_id) if provider_id else None)
        url = self._models_url(provider)
        headers = self._discovery_headers(provider, secret)
        try:
            async with httpx.AsyncClient(timeout=DISCOVERY_TIMEOUT, follow_redirects=False) as client:
                response = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise ValidationError("provider_discovery_failed", f"无法连接模型服务：{type(exc).__name__}") from exc
        if response.status_code >= 400:
            raise ValidationError(
                "provider_discovery_failed",
                f"模型列表请求失败：HTTP {response.status_code}",
            )
        if len(response.content) > MAX_DISCOVERY_BYTES:
            raise ValidationError("provider_discovery_failed", "模型列表响应过大")
        try:
            payload = response.json()
        except ValueError as exc:
            content_type = getattr(response, "headers", {}).get("content-type", "").split(";")[0].strip()
            suffix = f"（Content-Type: {content_type}）" if content_type else ""
            raise ValidationError(
                "provider_discovery_failed",
                f"模型列表不是有效 JSON{suffix}；请检查 Base URL 是否指向 API 根路径",
            ) from exc
        items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return [], "该服务不支持模型列表，请手动添加模型"
        models: list[dict] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id") or "").strip()
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            display_name = str(item.get("display_name") or item.get("name") or model_id)
            models.append({"id": model_id, "display_name": display_name})
        if not models:
            return [], "模型列表为空，请手动添加模型"
        return models, None