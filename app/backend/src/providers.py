from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse, urlsplit, urlunsplit

import httpx
import yaml
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from db_models import (
    ConversationRecord,
    ExpertRecord,
    ProviderAccountRecord,
    ProviderConfigImportRecord,
    ProviderModelRecord,
    RunRecord,
    WorkspaceRuntimeConfigRecord,
)
from errors import ConflictError, NotFoundError, ValidationError
from reasoning import REASONING_LEVELS, resolve_reasoning_level
from secret_store import SecretStore, SecretStoreError

if TYPE_CHECKING:
    from store import WorkbenchStore

PROTOCOLS = ("openai-chat", "openai-responses", "anthropic-messages")
METADATA_SOURCES = ("preset", "discovered", "default", "manual")
DEFAULT_REASONING_LEVELS = list(REASONING_LEVELS)
DEFAULT_REASONING_LEVEL = "medium"
DEFAULT_CONTEXT_WINDOW = 512_000
DEFAULT_MAX_OUTPUT_TOKENS = 128_000
MAX_DISCOVERY_BYTES = 2 * 1024 * 1024
DISCOVERY_TIMEOUT = 10.0
SENSITIVE_HEADER_WORDS = ("authorization", "api-key", "apikey", "x-api-key", "token", "secret", "cookie")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _validate_url(value: str) -> str:
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValidationError("provider_url_invalid", "Base URL 必须是 http 或 https 地址")
    if parsed.username or parsed.password:
        raise ValidationError("provider_url_invalid", "Base URL 不能包含用户名或密码")
    return value.strip().rstrip("/")


def normalize_base_url(value: str, protocol: str) -> str:
    """仅给根路径的 OpenAI 兼容 API 补 /v1。"""
    validated = _validate_url(value)
    if protocol not in {"openai-chat", "openai-responses"}:
        return validated
    parsed = urlsplit(validated)
    if parsed.path in {"", "/"}:
        return urlunsplit((parsed.scheme, parsed.netloc, "/v1", parsed.query, parsed.fragment))
    return validated


def _nonnegative_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, parsed)


@dataclass
class ProviderModel:
    id: str
    display_name: str = ""
    context_window: int = 0
    max_output_tokens: int = 0
    application_context_window: int = 0
    application_max_output_tokens: int = 0
    input_modalities: list[str] = field(default_factory=list)
    thinking: bool | None = None
    reasoning_levels: list[str] = field(default_factory=list)
    default_reasoning_level: str | None = None
    metadata_source: str = "manual"
    metadata_sources: dict[str, str] = field(default_factory=dict)
    fetched_at: str | None = None

    def __post_init__(self) -> None:
        self.id = self.id.strip()
        if not self.id:
            raise ValidationError("provider_model_invalid", "模型 ID 不能为空")
        self.display_name = (self.display_name or self.id).strip()
        self.context_window = _nonnegative_int(self.context_window)
        self.max_output_tokens = _nonnegative_int(self.max_output_tokens)
        self.application_context_window = _nonnegative_int(self.application_context_window)
        self.application_max_output_tokens = _nonnegative_int(self.application_max_output_tokens)
        self.input_modalities = list(
            dict.fromkeys(str(item).strip() for item in self.input_modalities if str(item).strip())
        )
        if self.metadata_source not in METADATA_SOURCES:
            raise ValidationError("provider_model_invalid", "模型元数据来源无效")
        self.reasoning_levels = list(
            dict.fromkeys(str(item).strip() for item in self.reasoning_levels if str(item).strip())
        )
        unknown_levels = [item for item in self.reasoning_levels if item not in REASONING_LEVELS]
        if unknown_levels:
            raise ValidationError("provider_model_invalid", f"不支持的 Reasoning 档位：{unknown_levels[0]}")
        self.reasoning_levels.sort(key=REASONING_LEVELS.index)
        if self.default_reasoning_level is not None:
            self.default_reasoning_level = str(self.default_reasoning_level).strip() or None
            if self.default_reasoning_level not in self.reasoning_levels:
                raise ValidationError("provider_model_invalid", "默认 Reasoning 档位必须属于已选档位")
        self.metadata_sources = {
            str(key): str(value) for key, value in self.metadata_sources.items() if str(value) in METADATA_SOURCES
        }
        if self.metadata_source == "manual" and "manual" not in self.metadata_sources.values():
            self.metadata_sources = {
                key: "manual"
                for key in (
                    "display_name",
                    "context_window",
                    "max_output_tokens",
                    "input_modalities",
                    "thinking",
                    "reasoning_levels",
                    "default_reasoning_level",
                )
            }

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ProviderModel:
        return cls(
            id=str(data.get("id", "")),
            display_name=str(data.get("display_name", "")),
            context_window=_nonnegative_int(data.get("context_window")),
            max_output_tokens=_nonnegative_int(data.get("max_output_tokens")),
            application_context_window=_nonnegative_int(data.get("application_context_window")),
            application_max_output_tokens=_nonnegative_int(data.get("application_max_output_tokens")),
            input_modalities=[str(item) for item in data.get("input_modalities") or []],
            thinking=data.get("thinking") if isinstance(data.get("thinking"), bool) else None,
            reasoning_levels=[str(item) for item in data.get("reasoning_levels") or []],
            default_reasoning_level=data.get("default_reasoning_level"),
            metadata_source=str(data.get("metadata_source", "manual")),
            metadata_sources={str(k): str(v) for k, v in (data.get("metadata_sources") or {}).items()},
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
    secret_ref: str | None = None
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", self.id):
            raise ValidationError("provider_id_invalid", "Provider ID 只能使用小写字母、数字、点、下划线和连字符")
        if not self.name.strip():
            raise ValidationError("provider_name_invalid", "Provider 名称不能为空")
        if self.protocol not in PROTOCOLS:
            raise ValidationError("provider_protocol_invalid", "不支持的 Provider 协议")
        self.base_url = normalize_base_url(self.base_url, self.protocol)
        if self.models_path is not None:
            self.models_path = self.models_path.strip() or None
            if self.models_path and not self.models_path.startswith("/"):
                raise ValidationError("provider_models_path_invalid", "模型列表路径必须以 / 开头")
        if self.secret_ref is None:
            self.secret_ref = secret_ref_for(self.id)
        self.default_headers = {str(key): str(value) for key, value in self.default_headers.items()}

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
            secret_ref=data.get("secret_ref"),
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
        "icon": "deepseek",
    },
    {
        "id": "minimax",
        "name": "MiniMax",
        "protocol": "openai-chat",
        "base_url": "https://api.minimaxi.com/v1",
        "models_path": "/models",
        "icon": "minimax",
    },
    {
        "id": "kimi",
        "name": "Kimi",
        "protocol": "openai-chat",
        "base_url": "https://api.moonshot.cn/v1",
        "models_path": "/models",
        "icon": "kimi",
    },
    {
        "id": "alibaba-bailian",
        "name": "阿里云百炼",
        "protocol": "openai-chat",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models_path": "/models",
        "icon": "alibaba-cloud",
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "protocol": "openai-chat",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models_path": "/models",
        "icon": "zhipu",
    },
    {
        "id": "volcengine",
        "name": "火山方舟",
        "protocol": "openai-chat",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models_path": "/models",
        "icon": "volcengine",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动",
        "protocol": "openai-chat",
        "base_url": "https://api.siliconflow.cn/v1",
        "models_path": "/models",
        "icon": "siliconflow",
    },
]


def secret_ref_for(provider_id: str) -> str:
    return f"provider/{provider_id}/api_key"


def is_sensitive_header(key: str) -> bool:
    lowered = key.strip().lower()
    return any(word in lowered for word in SENSITIVE_HEADER_WORDS)


def split_headers(
    headers: dict[str, str],
    existing_secret_headers: dict[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """把敏感 header 值移出 SQLite；*** 表示保留已有密钥值。"""
    existing = existing_secret_headers or {}
    public: dict[str, str] = {}
    secret: dict[str, str] = {}
    for key, value in headers.items():
        text = str(value)
        if not is_sensitive_header(key):
            public[key] = text
        elif text == "***" and key in existing:
            secret[key] = existing[key]
        elif text != "***":
            secret[key] = text
    return public, secret


def _empty_bundle() -> dict[str, Any]:
    return {"api_key": None, "headers": {}}


def _decode_bundle(raw: str | None) -> dict[str, Any]:
    if raw is None:
        return _empty_bundle()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SecretStoreError("secret_store_corrupt", "Provider 密钥记录损坏，拒绝覆盖") from exc
    if not isinstance(payload, dict):
        raise SecretStoreError("secret_store_corrupt", "Provider 密钥记录结构无效")
    api_key = payload.get("api_key")
    headers = payload.get("headers")
    if api_key is not None and not isinstance(api_key, str):
        raise SecretStoreError("secret_store_corrupt", "Provider API Key 记录无效")
    if headers is None:
        headers = {}
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise SecretStoreError("secret_store_corrupt", "Provider 敏感 header 记录无效")
    return {"api_key": api_key, "headers": dict(headers)}


def _encode_bundle(bundle: dict[str, Any]) -> str:
    return json.dumps(bundle, ensure_ascii=False, sort_keys=True)


def merge_discovered_models(existing: list[ProviderModel], discovered: list[ProviderModel]) -> list[ProviderModel]:
    """按字段合并：Manual 字段保留，其余字段接受新发现值。"""
    by_id = {model.id: model for model in existing}
    merged: list[ProviderModel] = []
    seen: set[str] = set()
    fields = (
        "display_name",
        "context_window",
        "max_output_tokens",
        "input_modalities",
        "thinking",
        "reasoning_levels",
        "default_reasoning_level",
    )
    for found in discovered:
        previous = by_id.get(found.id)
        seen.add(found.id)
        if previous is None:
            merged.append(found)
            continue
        # 旧数据只有模型级 manual，没有逐字段来源：保留整行，避免升级后覆盖用户手工值。
        if previous.metadata_source == "manual" and not previous.metadata_sources:
            merged.append(previous)
            continue
        sources = dict(previous.metadata_sources)
        values = {
            "display_name": previous.display_name,
            "context_window": previous.context_window,
            "max_output_tokens": previous.max_output_tokens,
            "input_modalities": list(previous.input_modalities),
            "thinking": previous.thinking,
            "reasoning_levels": list(previous.reasoning_levels),
            "default_reasoning_level": previous.default_reasoning_level,
        }
        for key in fields:
            if sources.get(key) != "manual":
                values[key] = getattr(found, key)
                source = found.metadata_sources.get(key)
                if source:
                    sources[key] = source
        if values["default_reasoning_level"] not in values["reasoning_levels"]:
            if values["reasoning_levels"]:
                fallback = (
                    DEFAULT_REASONING_LEVEL
                    if DEFAULT_REASONING_LEVEL in values["reasoning_levels"]
                    else values["reasoning_levels"][0]
                )
                values["default_reasoning_level"] = fallback
                sources["default_reasoning_level"] = "default"
            else:
                values["default_reasoning_level"] = None
        source_values = set(sources.values())
        metadata_source = (
            "manual"
            if "manual" in source_values
            else "discovered"
            if "discovered" in source_values
            else "default"
            if "default" in source_values
            else found.metadata_source
        )
        merged.append(
            ProviderModel(
                id=found.id,
                display_name=str(values["display_name"] or found.display_name),
                context_window=int(values["context_window"]),
                max_output_tokens=int(values["max_output_tokens"]),
                application_context_window=previous.application_context_window,
                application_max_output_tokens=previous.application_max_output_tokens,
                input_modalities=list(values["input_modalities"]),
                thinking=values["thinking"] if isinstance(values["thinking"], bool) else None,
                reasoning_levels=list(values["reasoning_levels"]),
                default_reasoning_level=values["default_reasoning_level"],
                metadata_source=metadata_source,
                metadata_sources=sources,
                fetched_at=found.fetched_at,
            )
        )
    merged.extend(model for model in existing if model.id not in seen)
    return merged


class ProviderService:
    """Provider 权威仓储、旧配置导入、模型发现与专家绑定校验。"""

    def __init__(self, store: WorkbenchStore, secrets: SecretStore | None = None):
        self.store = store
        self.data_dir = store.data_dir
        self.secrets = secrets or SecretStore(self.data_dir)

    def presets(self) -> list[dict]:
        return [dict(item) for item in PRESETS]

    @staticmethod
    def _from_account(row: ProviderAccountRecord) -> ProviderRecord:
        return ProviderRecord(
            id=row.id,
            name=row.name,
            protocol=row.protocol,
            base_url=row.base_url,
            models_path=row.models_path,
            default_headers=dict(row.default_headers or {}),
            enabled=bool(row.enabled),
            models=[
                ProviderModel(
                    id=model.id,
                    display_name=model.display_name,
                    context_window=model.context_window,
                    max_output_tokens=model.max_output_tokens,
                    application_context_window=model.application_context_window,
                    application_max_output_tokens=model.application_max_output_tokens,
                    input_modalities=list(model.input_modalities or []),
                    thinking=model.thinking,
                    reasoning_levels=list(model.reasoning_levels or []),
                    default_reasoning_level=model.default_reasoning_level,
                    metadata_source=model.metadata_source,
                    metadata_sources=dict(model.metadata_sources or {}),
                    fetched_at=model.fetched_at,
                )
                for model in row.models
            ],
            secret_ref=row.secret_ref,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _account_values(record: ProviderRecord) -> dict[str, Any]:
        return {
            "id": record.id,
            "name": record.name,
            "protocol": record.protocol,
            "base_url": record.base_url,
            "models_path": record.models_path,
            "default_headers": dict(record.default_headers),
            "enabled": record.enabled,
            "secret_ref": record.secret_ref or secret_ref_for(record.id),
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    @staticmethod
    def _model_values(record: ProviderRecord) -> list[dict[str, Any]]:
        return [
            {
                "id": model.id,
                "position": index,
                "display_name": model.display_name,
                "context_window": model.context_window,
                "max_output_tokens": model.max_output_tokens,
                "application_context_window": model.application_context_window,
                "application_max_output_tokens": model.application_max_output_tokens,
                "input_modalities": list(model.input_modalities),
                "thinking": model.thinking,
                "reasoning_levels": list(model.reasoning_levels),
                "default_reasoning_level": model.default_reasoning_level,
                "metadata_source": model.metadata_source,
                "metadata_sources": dict(model.metadata_sources),
                "fetched_at": model.fetched_at,
            }
            for index, model in enumerate(record.models)
        ]

    def _get_row(self, session, provider_id: str) -> ProviderAccountRecord | None:
        return session.scalar(
            select(ProviderAccountRecord)
            .where(ProviderAccountRecord.id == provider_id)
            .options(selectinload(ProviderAccountRecord.models))
        )

    def list(self) -> list[ProviderRecord]:
        with self.store.sessions() as session:
            rows = session.scalars(
                select(ProviderAccountRecord)
                .options(selectinload(ProviderAccountRecord.models))
                .order_by(ProviderAccountRecord.created_at, ProviderAccountRecord.id)
            )
            return [self._from_account(row) for row in rows]

    def get(self, provider_id: str) -> ProviderRecord:
        with self.store.sessions() as session:
            row = self._get_row(session, provider_id)
            if row is None:
                raise NotFoundError("provider_not_found", "Provider 不存在")
            return self._from_account(row)

    def _bundle_for(self, record: ProviderRecord) -> dict[str, Any]:
        return _decode_bundle(self.secrets.get(record.secret_ref or secret_ref_for(record.id)))

    def secret_bundle(self, provider_id: str) -> dict[str, Any]:
        return self._bundle_for(self.get(provider_id))

    def secret_configured(self, provider_id: str) -> bool:
        record = self.get(provider_id)
        return bool(self._bundle_for(record).get("api_key"))

    def resolved_headers(self, provider_id: str) -> dict[str, str]:
        record = self.get(provider_id)
        bundle = self._bundle_for(record)
        return {**record.default_headers, **bundle["headers"]}

    def public_headers(self, record: ProviderRecord) -> dict[str, str]:
        bundle = self._bundle_for(record)
        result = dict(record.default_headers)
        for key in bundle["headers"]:
            result[key] = "***"
        return result

    def _write_bundle(self, record: ProviderRecord, bundle: dict[str, Any]) -> None:
        ref = record.secret_ref or secret_ref_for(record.id)
        if not bundle.get("api_key") and not bundle.get("headers"):
            self.secrets.delete(ref)
            return
        self.secrets.set(ref, _encode_bundle(bundle))

    def create(self, record: ProviderRecord, credential: str | None = None) -> ProviderRecord:
        if credential is not None and not credential.strip():
            raise ValidationError("provider_credential_invalid", "API Key 不能为空")
        if any(item.id == record.id for item in self.list()):
            raise ConflictError("provider_exists", "Provider ID 已存在")
        public, sensitive = split_headers(record.default_headers)
        record.default_headers = public
        record.secret_ref = secret_ref_for(record.id)
        bundle = {"api_key": credential.strip() if credential else None, "headers": sensitive}
        self._write_bundle(record, bundle)
        try:
            with self.store.sessions.begin() as session:
                row = ProviderAccountRecord(**self._account_values(record))
                row.models = [
                    ProviderModelRecord(provider_id=record.id, **values) for values in self._model_values(record)
                ]
                session.add(row)
        except IntegrityError as exc:
            self._write_bundle(record, _empty_bundle())
            raise ConflictError("provider_exists", "Provider ID 已存在") from exc
        return self.get(record.id)

    def update(self, provider_id: str, patch: dict) -> ProviderRecord:
        with self.store.sessions.begin() as session:
            row = self._get_row(session, provider_id)
            if row is None:
                raise NotFoundError("provider_not_found", "Provider 不存在")
            data = self._from_account(row).to_dict()
            data["default_headers"] = dict(row.default_headers or {})
            bundle = _decode_bundle(self.secrets.get(row.secret_ref or secret_ref_for(provider_id)))
            if "default_headers" in patch and patch["default_headers"] is not None:
                public, sensitive = split_headers(
                    {str(k): str(v) for k, v in patch["default_headers"].items()},
                    bundle["headers"],
                )
                data["default_headers"] = public
                bundle["headers"] = sensitive
            for key in ("name", "protocol", "base_url", "enabled"):
                if key in patch and patch[key] is not None:
                    data[key] = patch[key]
            if "models_path" in patch:
                data["models_path"] = patch["models_path"]
            if "models" in patch and patch["models"] is not None:
                existing = {model.id: model for model in self._from_account(row).models}
                incoming = [ProviderModel.from_dict(item) for item in patch["models"]]
                resolved: list[ProviderModel] = []
                for model in incoming:
                    previous = existing.get(model.id)
                    keep_manual = (
                        previous is not None
                        and previous.metadata_source == "manual"
                        and model.metadata_source != "manual"
                    )
                    keep_discovered = (
                        previous is not None
                        and previous.metadata_source == "discovered"
                        and model.metadata_source == "preset"
                    )
                    if keep_manual or keep_discovered:
                        resolved.append(previous)
                    else:
                        resolved.append(model)
                data["models"] = [model.to_dict() for model in resolved]
            data["updated_at"] = _now()
            record = ProviderRecord.from_dict(data)
            record.default_headers = dict(data["default_headers"])
            record.secret_ref = row.secret_ref or secret_ref_for(provider_id)
            self._write_bundle(record, bundle)
            for key in ("name", "protocol", "base_url", "models_path", "default_headers", "enabled", "updated_at"):
                setattr(row, key, getattr(record, key))
            row.models.clear()
            row.models.extend(
                ProviderModelRecord(provider_id=provider_id, **values) for values in self._model_values(record)
            )
        return self.get(provider_id)

    def delete(self, provider_id: str) -> set[str]:
        if self.store.provider_active_run_ids(provider_id):
            raise ConflictError("provider_in_use", "Provider 仍有活动 Run，请先停止或等待完成")
        if self.store.provider_bound_runtime_ids(provider_id):
            raise ConflictError("provider_in_use", "Provider 仍被 Workspace 运行配置引用，请先解除绑定")
        with self.store.sessions.begin() as session:
            row = self._get_row(session, provider_id)
            if row is None:
                raise NotFoundError("provider_not_found", "Provider 不存在")
            ref = row.secret_ref or secret_ref_for(provider_id)
            runtime_ids = self.store.detach_provider(provider_id, session)
            session.delete(row)
        self.secrets.delete(ref)
        return runtime_ids

    def set_credential(self, provider_id: str, secret: str) -> None:
        if not secret.strip():
            raise ValidationError("provider_credential_invalid", "API Key 不能为空")
        record = self.get(provider_id)
        bundle = self._bundle_for(record)
        bundle["api_key"] = secret.strip()
        self._write_bundle(record, bundle)

    def delete_credential(self, provider_id: str) -> None:
        record = self.get(provider_id)
        bundle = self._bundle_for(record)
        bundle["api_key"] = None
        self._write_bundle(record, bundle)

    def validate_binding(self, provider_id: str | None, model_id: str | None) -> None:
        if provider_id is None:
            return
        provider = self.get(provider_id)
        if not provider.enabled:
            raise ValidationError("provider_disabled", "Provider 已停用")
        if model_id is None or not any(model.id == model_id for model in provider.models):
            raise ValidationError("model_not_found", "Provider 中没有该模型")

    def validate_reasoning_level(self, provider_id: str, model_id: str, level: str | None) -> None:
        provider = self.get(provider_id)
        meta = next((item for item in provider.models if item.id == model_id), None)
        if meta is None:
            raise ValidationError("model_not_found", "Provider 中没有该模型")
        resolve_reasoning_level(meta, level)

    @staticmethod
    def _models_url(provider: ProviderRecord) -> str:
        if provider.models_path:
            return provider.base_url + provider.models_path
        if provider.protocol == "anthropic-messages":
            return provider.base_url + "/v1/models"
        return provider.base_url + "/models"

    @staticmethod
    def _discovery_headers(
        provider: ProviderRecord,
        api_key: str | None,
        sensitive_headers: dict[str, str],
    ) -> dict[str, str]:
        headers = {**provider.default_headers, **sensitive_headers}
        if provider.protocol == "anthropic-messages":
            headers.setdefault("anthropic-version", "2023-06-01")
            if api_key:
                headers["x-api-key"] = api_key
        elif api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    @staticmethod
    def _metadata_int(item: dict, names: tuple[str, ...], nested: tuple[str, ...] = ()) -> int:
        for name in names:
            value = item.get(name)
            if isinstance(value, dict):
                continue
            parsed = _nonnegative_int(value)
            if parsed:
                return parsed
        for container in nested:
            value = item.get(container)
            if not isinstance(value, dict):
                continue
            for name in names:
                parsed = _nonnegative_int(value.get(name))
                if parsed:
                    return parsed
        return 0

    @staticmethod
    def _normalize_reasoning_level(value: Any) -> str | None:
        if value is None or not str(value).strip():
            return None
        key = str(value).strip().lower().replace("_", "-").replace(" ", "-")
        aliases = {
            "none": "off",
            "disabled": "off",
            "minimum": "minimal",
            "extra-high": "xhigh",
            "x-high": "xhigh",
            "extrahigh": "xhigh",
            "maximum": "max",
        }
        key = aliases.get(key, key)
        return key if key in REASONING_LEVELS else None

    @classmethod
    def _discovered_reasoning_levels(cls, item: dict) -> list[str] | None:
        capabilities = item.get("capabilities")
        candidates: list[Any] = []
        found = False
        for raw in (
            item.get("reasoning_levels"),
            item.get("reasoning_efforts"),
            capabilities.get("reasoning_levels") if isinstance(capabilities, dict) else None,
            capabilities.get("reasoning_efforts") if isinstance(capabilities, dict) else None,
        ):
            if raw is None:
                continue
            found = True
            if isinstance(raw, dict):
                candidates.extend(raw.keys())
            elif isinstance(raw, list):
                candidates.extend(raw)
        thinking = item.get("thinking")
        if isinstance(thinking, dict) and isinstance(thinking.get("levels"), list):
            found = True
            candidates.extend(thinking["levels"])
        if not found:
            return None
        levels = [cls._normalize_reasoning_level(value) for value in candidates]
        return sorted(dict.fromkeys(value for value in levels if value), key=REASONING_LEVELS.index)

    @classmethod
    def _discovered_default_level(cls, item: dict, levels: list[str]) -> tuple[str | None, bool]:
        capabilities = item.get("capabilities")
        values = [
            item.get("default_reasoning_level"),
            item.get("default_reasoning_effort"),
            capabilities.get("default_reasoning_level") if isinstance(capabilities, dict) else None,
            item.get("reasoning", {}).get("default") if isinstance(item.get("reasoning"), dict) else None,
        ]
        for value in values:
            normalized = cls._normalize_reasoning_level(value)
            if normalized and normalized in levels:
                return normalized, True
        if not levels:
            return None, False
        fallback = DEFAULT_REASONING_LEVEL if DEFAULT_REASONING_LEVEL in levels else levels[0]
        return fallback, False

    @classmethod
    def _discovered_model(cls, item: dict) -> ProviderModel:
        model_id = str(item.get("id") or "").strip()
        display_name = str(item.get("display_name") or item.get("name") or model_id)
        context = cls._metadata_int(
            item,
            ("context_window", "context_length", "max_context_length", "max_input_tokens", "input_token_limit"),
            ("limits",),
        )
        output = cls._metadata_int(
            item,
            ("max_output_tokens", "max_tokens", "output_token_limit"),
            ("limits",),
        )
        modalities = item.get("input_modalities")
        if modalities is None and isinstance(item.get("capabilities"), dict):
            modalities = item["capabilities"].get("input_modalities")
        if modalities is None and isinstance(item.get("modalities"), dict):
            modalities = item["modalities"].get("input")
        thinking = item.get("thinking")
        if thinking is None and isinstance(item.get("capabilities"), dict):
            thinking = item["capabilities"].get("thinking")

        sources: dict[str, str] = {"display_name": "discovered"}
        if context:
            sources["context_window"] = "discovered"
        else:
            context = DEFAULT_CONTEXT_WINDOW
            sources["context_window"] = "default"
        if output:
            sources["max_output_tokens"] = "discovered"
        else:
            output = DEFAULT_MAX_OUTPUT_TOKENS
            sources["max_output_tokens"] = "default"
        if isinstance(modalities, list) and modalities:
            input_modalities = [str(value) for value in modalities if str(value).strip()]
            sources["input_modalities"] = "discovered"
        else:
            input_modalities = ["text"]
            sources["input_modalities"] = "default"
        if not input_modalities:
            input_modalities = ["text"]
            sources["input_modalities"] = "default"

        discovered_levels = cls._discovered_reasoning_levels(item)
        if discovered_levels is None:
            levels = list(DEFAULT_REASONING_LEVELS)
            sources["reasoning_levels"] = "default"
        else:
            levels = discovered_levels
            sources["reasoning_levels"] = "discovered"
        default_level, default_discovered = cls._discovered_default_level(item, levels)
        if default_level is not None:
            sources["default_reasoning_level"] = "discovered" if default_discovered else "default"
        if isinstance(thinking, bool):
            sources["thinking"] = "discovered"

        return ProviderModel(
            id=model_id,
            display_name=display_name,
            context_window=context,
            max_output_tokens=output,
            input_modalities=input_modalities,
            thinking=thinking if isinstance(thinking, bool) else None,
            reasoning_levels=levels,
            default_reasoning_level=default_level,
            metadata_source="discovered" if any(source == "discovered" for source in sources.values()) else "default",
            metadata_sources=sources,
            fetched_at=_now(),
        )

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
        existing = self.get(provider_id) if provider_id else None
        public, request_sensitive = split_headers(default_headers)
        if existing:
            bundle = self._bundle_for(existing)
            secret = api_key or bundle.get("api_key")
            sensitive = {**bundle["headers"], **request_sensitive}
        else:
            secret = api_key
            sensitive = request_sensitive
        provider = ProviderRecord(
            id=provider_id or "draft",
            name=existing.name if existing else "draft",
            protocol=protocol,
            base_url=base_url,
            models_path=models_path,
            default_headers=public,
        )
        url = self._models_url(provider)
        headers = self._discovery_headers(provider, secret, sensitive)
        try:
            # 模型发现不继承宿主的 HTTP(S)_PROXY/ALL_PROXY。httpx 不支持常见代理工具写入的
            # socks:// 形式，且在本机代理不可用时会在客户端构造阶段直接抛出 500。
            # 这里固定直连上游，避免用户级代理配置改变本机服务的网络边界。
            async with httpx.AsyncClient(
                timeout=DISCOVERY_TIMEOUT,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                response = await client.get(url, headers=headers)
        except ValueError as exc:
            raise ValidationError(
                "provider_discovery_failed",
                "无法创建模型服务请求，请检查 Base URL 后重试",
            ) from exc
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
        models: list[ProviderModel] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            model = self._discovered_model(item)
            if not model.id or model.id in seen:
                continue
            seen.add(model.id)
            models.append(model)
        if not models:
            return [], "模型列表为空，请手动添加模型"
        if existing:
            models = merge_discovered_models(existing.models, models)
        return [model.to_dict() for model in models], None

    def export_config(self) -> dict:
        """显式导出 JSON；不包含任何密钥或敏感 header 值。"""
        providers = []
        for record in self.list():
            payload = record.to_dict()
            payload["default_headers"] = dict(record.default_headers)
            payload.pop("secret_ref", None)
            providers.append(payload)
        return {"version": 1, "providers": providers}

    def import_config(self, payload: dict) -> list[ProviderRecord]:
        """显式 JSON 导入；只写配置，密钥仍由 SecretStore 单独管理。"""
        items = payload.get("providers") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise ValidationError("providers_import_invalid", "导入内容必须包含 providers 列表")
        records: list[ProviderRecord] = []
        seen: dict[str, str] = {}
        for item in items:
            if not isinstance(item, dict):
                raise ValidationError("providers_import_invalid", "Provider 条目必须是对象")
            record = ProviderRecord.from_dict(item)
            normalized = json.dumps(record.to_dict(), sort_keys=True, ensure_ascii=False)
            if record.id in seen and seen[record.id] != normalized:
                raise ValidationError("providers_import_invalid", f"Provider ID {record.id} 重复且内容冲突")
            if record.id not in seen:
                seen[record.id] = normalized
                records.append(record)
        with self.store.sessions.begin() as session:
            for record in records:
                if self._get_row(session, record.id):
                    raise ConflictError("provider_exists", f"Provider {record.id} 已存在")
                public, _ = split_headers(record.default_headers)
                record.default_headers = public
                record.secret_ref = secret_ref_for(record.id)
                row = ProviderAccountRecord(**self._account_values(record))
                row.models = [
                    ProviderModelRecord(provider_id=record.id, **values) for values in self._model_values(record)
                ]
                session.add(row)
        return [self.get(record.id) for record in records]

    def _validate_references(self, session, provider_ids: set[str], models: dict[str, set[str]]) -> None:
        experts = list(session.scalars(select(ExpertRecord).where(ExpertRecord.provider_id.is_not(None))))
        runtime_configs = list(
            session.scalars(
                select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.provider_id.is_not(None))
            )
        )
        conversations = list(
            session.scalars(select(ConversationRecord).where(ConversationRecord.provider_id.is_not(None)))
        )
        runs = list(session.scalars(select(RunRecord).where(RunRecord.provider_id.is_not(None))))
        for label, rows in (
            ("expert", experts),
            ("runtime_config", runtime_configs),
            ("conversation", conversations),
            ("run", runs),
        ):
            for row in rows:
                provider_id = row.provider_id
                if provider_id not in provider_ids:
                    raise ValidationError(
                        "providers_import_reference_invalid",
                        f"{label} {row.id} 引用了迁移配置中不存在的 Provider {provider_id}",
                    )
                if label != "run" and getattr(row, "model", None) and row.model not in models.get(provider_id, set()):
                    raise ValidationError(
                        "providers_import_reference_invalid",
                        f"{label} {row.id} 引用了 Provider {provider_id} 中不存在的模型 {row.model}",
                    )

    def import_legacy_config(self) -> dict | None:
        """一次性导入 providers.yaml/credentials.json；成功标记后才停止读取旧文件。"""
        path = self.data_dir / "providers.yaml"
        if not path.exists():
            return None
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValidationError("providers_import_invalid", "providers.yaml 无法读取") from exc
        source_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with self.store.sessions() as session:
            if session.scalar(
                select(ProviderConfigImportRecord).where(ProviderConfigImportRecord.source_hash == source_hash)
            ):
                return {"skipped": True, "reason": "already_imported"}
            if session.scalar(select(ProviderConfigImportRecord.id).limit(1)):
                return {"skipped": True, "reason": "import_already_completed"}
        try:
            payload = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise ValidationError("providers_import_invalid", "providers.yaml 不是有效 YAML") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("providers"), list):
            raise ValidationError("providers_import_invalid", "providers.yaml 必须包含 providers 列表")
        records: list[ProviderRecord] = []
        seen: dict[str, str] = {}
        for item in payload["providers"]:
            if not isinstance(item, dict):
                raise ValidationError("providers_import_invalid", "Provider 条目必须是对象")
            record = ProviderRecord.from_dict(item)
            normalized = json.dumps(record.to_dict(), sort_keys=True, ensure_ascii=False)
            if record.id in seen and seen[record.id] != normalized:
                raise ValidationError("providers_import_invalid", f"Provider ID {record.id} 重复且内容冲突")
            if record.id not in seen:
                seen[record.id] = normalized
                records.append(record)
        provider_ids = {record.id for record in records}
        model_ids = {record.id: {model.id for model in record.models} for record in records}
        credentials: dict[str, str] = {}
        credentials_path = self.data_dir / "credentials.json"
        if credentials_path.exists():
            try:
                credential_payload = json.loads(credentials_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValidationError("providers_import_invalid", "credentials.json 无法读取") from exc
            if not isinstance(credential_payload, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in credential_payload.items()
            ):
                raise ValidationError("providers_import_invalid", "credentials.json 结构无效")
            credentials = credential_payload

        backup = path.with_name(f"providers.yaml.import-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}.bak")
        try:
            shutil.copy2(path, backup)
            if backup.stat().st_mode & 0o077:
                backup.chmod(0o600)
        except OSError as exc:
            raise ValidationError("providers_import_invalid", "无法备份 providers.yaml") from exc

        with self.store.sessions() as session:
            self._validate_references(session, provider_ids, model_ids)
            for record in records:
                if self._get_row(session, record.id):
                    raise ConflictError("provider_exists", f"Provider {record.id} 已存在")
        try:
            for record in records:
                public, sensitive = split_headers(record.default_headers)
                record.default_headers = public
                record.secret_ref = secret_ref_for(record.id)
                self._write_bundle(
                    record,
                    {"api_key": credentials.get(record.id), "headers": sensitive},
                )
            with self.store.sessions.begin() as session:
                for record in records:
                    row = ProviderAccountRecord(**self._account_values(record))
                    row.models = [
                        ProviderModelRecord(provider_id=record.id, **values) for values in self._model_values(record)
                    ]
                    session.add(row)
                session.flush()
                self._validate_references(session, provider_ids, model_ids)
                session.add(
                    ProviderConfigImportRecord(
                        source_path=str(path),
                        source_hash=source_hash,
                        backup_path=str(backup),
                        provider_count=len(records),
                        imported_at=_now(),
                    )
                )
        except IntegrityError as exc:
            for record in records:
                self.secrets.delete(record.secret_ref)
            raise ConflictError("provider_exists", "Provider ID 已存在，旧配置未导入") from exc
        except BaseException:
            for record in records:
                self.secrets.delete(record.secret_ref)
            raise
        if credentials_path.exists():
            credentials_path.unlink()
        return {
            "skipped": False,
            "provider_count": len(records),
            "backup_path": str(backup),
            "source_hash": source_hash,
        }
