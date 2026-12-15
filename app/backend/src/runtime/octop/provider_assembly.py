from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from config import Settings
from domain.policy import allowed_tools_for_run, policy_hash, security_snapshot, workspace_sandbox_policy
from errors import ValidationError
from providers import ProviderService, normalize_base_url
from reasoning import resolve_reasoning_level
from runtime_request import RuntimeRequest, config_hash, runtime_memory_namespace


class ProviderModelAssembly:
    """把 Host Provider/Model 选择装配为 Octop 配置与不可变 RuntimeRequest。"""

    def __init__(self, settings: Settings, providers: ProviderService):
        self.settings = settings
        self.providers = providers

    @staticmethod
    def protocol(protocol: str) -> tuple[str, str]:
        api_mode = "responses" if protocol == "openai-responses" else "chat_completions"
        return ("anthropic" if protocol == "anthropic-messages" else "openai"), api_mode

    def provider_configs(self, expert) -> tuple[list[Any], dict[str, str], str | None, str]:
        from octop_harness import ModelConfig, ProviderConfig

        selected_provider = getattr(expert, "provider_id", None)
        selected_model = str(getattr(expert, "model", "") or "")

        if selected_provider:
            record = self.providers.get(selected_provider)
            bundle = self.providers.secret_bundle(record.id)
            api_key = bundle.get("api_key")
            if not api_key:
                raise RuntimeError(f"Provider {record.name} 未保存 API Key")
            headers = self.providers.resolved_headers(record.id)
            thinking = getattr(expert, "thinking", None)
            models = [self.model_config(meta, record.protocol, thinking) for meta in record.models]
            if not models:
                raise RuntimeError(f"Provider {record.name} 没有可用模型")
            protocol, _ = self.protocol(record.protocol)
            provider = ProviderConfig(
                id=record.id,
                name=record.name,
                base_url=record.base_url,
                api_key=api_key,
                protocol=protocol,
                headers=headers,
                models=models,
            )
            if provider.get_model(selected_model) is None:
                raise RuntimeError(f"Provider {record.name} 中不存在模型 {selected_model}")
            fingerprint = config_hash(
                {
                    "id": provider.id,
                    "name": provider.name,
                    "base_url": provider.base_url,
                    "protocol": provider.protocol,
                    "headers": hashlib.sha256(
                        json.dumps(provider.headers, sort_keys=True, ensure_ascii=False).encode("utf-8")
                    ).hexdigest(),
                    "api_key": hashlib.sha256(api_key.encode("utf-8")).hexdigest(),
                    "models": [model.to_dict() for model in provider.models],
                }
            )
            return [provider], {provider.id: fingerprint}, provider.id, selected_model

        if not self.settings.openai_api_key:
            raise RuntimeError("未配置 OPENAI_API_KEY，无法启动真实模型")
        model = selected_model or self.settings.openai_model
        provider = ProviderConfig(
            id="openai-compatible",
            name="OpenAI-compatible",
            base_url=normalize_base_url(self.settings.openai_base_url, "openai-chat"),
            api_key=self.settings.openai_api_key,
            protocol="openai",
            models=[ModelConfig(id=model, input=["text"], thinking=getattr(expert, "thinking", None))],
        )
        fingerprint = config_hash(
            {
                "id": provider.id,
                "base_url": provider.base_url,
                "protocol": provider.protocol,
                "models": [item.to_dict() for item in provider.models],
            }
        )
        # 环境装配不是仓储 Provider；快照中保留 None，避免后续误查 ProviderService。
        return [provider], {provider.id: fingerprint}, None, model

    def provider_spec(self, expert):
        """兼容单 Provider 配置检查；Agent 配置只包含当前选中的 Provider。"""
        configs, _fingerprints, provider_id, model = self.provider_configs(expert)
        provider = (
            configs[0] if provider_id is None else next((item for item in configs if item.id == provider_id), None)
        )
        if provider is None:
            raise RuntimeError(f"Provider {provider_id} 未配置可用凭据")
        return provider, model

    def model_config(self, meta, protocol: str, thinking: bool | None):
        from octop_harness import ModelConfig

        _, api_mode = self.protocol(protocol)
        return ModelConfig(
            id=meta.id,
            name=meta.display_name,
            # 未知输入能力在存储与 UI 中保持 unknown；运行时协议必须提供至少一种模态。
            input=list(meta.input_modalities) or ["text"],
            thinking=thinking if thinking is not None else meta.thinking,
            context_window=meta.context_window,
            max_output_tokens=meta.max_output_tokens,
            api_mode=api_mode,
        )

    def resolve_reasoning_level(self, expert) -> str | None:
        requested = getattr(expert, "reasoning_level", None)
        selected_provider = getattr(expert, "provider_id", None)
        if not selected_provider:
            if requested is not None:
                raise ValidationError("reasoning_level_unsupported", "环境 Provider 未声明 Reasoning 支持档位")
            return None
        selected_model = str(getattr(expert, "model", "") or "")
        record = self.providers.get(selected_provider)
        meta = next((item for item in record.models if item.id == selected_model), None)
        if meta is None:
            raise ValueError(f"Provider {record.name} 中不存在模型 {selected_model}")
        return resolve_reasoning_level(meta, requested)

    def build_request(
        self,
        expert,
        *,
        a2ui_prompt_snippet: str,
        toolchain_manifest_hash: str | None = None,
    ) -> tuple[RuntimeRequest, list[Any], dict[str, str]]:
        if isinstance(expert, RuntimeRequest):
            raise TypeError("已持久化的 RuntimeRequest 不能重新推导 Provider 配置")
        workspace = str(Path(expert.workspace).resolve())
        agent_home = str(Path(expert.agent_home).resolve())
        memory_namespace = str(getattr(expert, "memory_namespace", "") or runtime_memory_namespace(str(expert.id)))
        sandbox_policy_digest = policy_hash(workspace_sandbox_policy(workspace))
        configs, fingerprints, provider_id, model = self.provider_configs(expert)
        a2ui_enabled = bool(getattr(expert, "a2ui_enabled", True))
        system_prompt = expert.prompt
        if a2ui_enabled:
            system_prompt += "\n" + a2ui_prompt_snippet
        revision = max(1, int(getattr(expert, "runtime_revision", 1) or 1))
        reasoning_level = self.resolve_reasoning_level(expert)
        allow_ask_expert = getattr(expert, "kind", None) == "workspace"
        allow_shell = bool(toolchain_manifest_hash)
        payload = {
            "runtime_id": str(expert.id),
            "workspace_id": expert.workspace_id,
            "scope_kind": str(getattr(expert, "scope_kind", "workspace")),
            "scope_id": str(getattr(expert, "scope_id", expert.workspace_id)),
            "workspace_dir": workspace,
            "agent_home": agent_home,
            "system_files_path": ".octop",
            "backend": {"type": "runtime_workspace_filesystem", "root_dir": workspace, "virtual_mode": True},
            "system_prompt": system_prompt,
            "memory_namespace": memory_namespace,
            "selected_provider": fingerprints.get(provider_id or configs[0].id),
            "security": security_snapshot(),
            "policy_hash": sandbox_policy_digest,
            "allowed_tools": list(allowed_tools_for_run(allow_shell=allow_shell)),
            "a2ui_enabled": a2ui_enabled,
            "reasoning_level": reasoning_level,
            "runtime_revision": revision,
            "allow_ask_expert": allow_ask_expert,
        }
        if toolchain_manifest_hash:
            payload["toolchain_manifest_hash"] = toolchain_manifest_hash
        digest = config_hash(payload)
        request = RuntimeRequest(
            runtime_id=str(expert.id),
            workspace_id=str(expert.workspace_id),
            workspace_dir=workspace,
            agent_home=agent_home,
            system_prompt=system_prompt,
            provider_id=provider_id,
            model=model,
            thinking=getattr(expert, "thinking", None),
            runtime_revision=revision,
            config_hash=digest,
            a2ui_enabled=a2ui_enabled,
            reasoning_level=reasoning_level,
            memory_namespace=memory_namespace,
            allow_ask_expert=allow_ask_expert,
            allow_shell=allow_shell,
        )
        return request, configs, fingerprints
