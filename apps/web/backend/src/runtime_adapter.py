from __future__ import annotations

import asyncio
import hashlib
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from a2ui_projector import A2UIStreamProjector, part_payload, table_message
from approval_actions import (
    ALLOWED_TOOL_NAMES,
    DISABLED_TOOL_NAMES,
    build_resume_decisions,
    normalize_hitl_event,
    resume_decision_value,
    security_policy,
    security_snapshot,
)
from config import Settings
from providers import ProviderService
from runtime_backend import RuntimeWorkspaceBackend
from runtime_request import RuntimeRequest, config_hash, runtime_memory_namespace

logger = logging.getLogger("syncore.workbench.runtime")


class RuntimeAdapter(Protocol):
    async def prepare_request(self, profile) -> RuntimeRequest: ...

    def request_from_run(self, run, profile) -> RuntimeRequest: ...

    async def stream(
        self,
        profile,
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: str | None,
    ) -> AsyncIterator[dict[str, Any]]: ...

    def cancel(self, profile, conversation_id: str) -> None: ...

    async def delete_conversation(self, profile, conversation_id: str) -> None: ...

    async def reconfigure(self, profile) -> None: ...

    async def invalidate_profiles(self, profile_ids: set[str]) -> None: ...

    async def close_profile(self, profile_id: str) -> None: ...

    async def close(self) -> None: ...


def _fake_request(profile) -> RuntimeRequest:
    if isinstance(profile, RuntimeRequest):
        return profile
    workspace = str(Path(profile.workspace).resolve())
    agent_home = str(Path(profile.agent_home).resolve())
    runtime_id = str(profile.id)
    digest = config_hash(
        {
            "runtime_id": runtime_id,
            "workspace_id": getattr(profile, "workspace_id", runtime_id),
            "workspace": workspace,
            "agent_home": agent_home,
            "prompt": getattr(profile, "prompt", ""),
        }
    )
    return RuntimeRequest(
        runtime_id=runtime_id,
        workspace_id=getattr(profile, "workspace_id", runtime_id),
        workspace_dir=workspace,
        agent_home=agent_home,
        system_prompt=getattr(profile, "prompt", ""),
        provider_id=getattr(profile, "provider_id", None),
        model=getattr(profile, "model", ""),
        thinking=getattr(profile, "thinking", None),
        runtime_revision=max(1, int(getattr(profile, "runtime_revision", 1) or 1)),
        config_hash=digest,
    )


class FakeRuntime:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.pending: dict[str, str] = {}

    async def prepare_request(self, profile) -> RuntimeRequest:
        return _fake_request(profile)

    def request_from_run(self, run, profile) -> RuntimeRequest:
        base = _fake_request(profile)
        return RuntimeRequest.from_run(run, profile, base.system_prompt)

    async def stream(self, profile, conversation_id, run_id, message, resume_decision):
        if resume_decision:
            self.pending.pop(conversation_id, None)
            if resume_decision_value(resume_decision)["decision"] == "approve":
                agent_home = profile.agent_home if isinstance(profile, RuntimeRequest) else profile.agent_home
                artifact = Path(agent_home) / "artifacts" / f"run-{run_id[:8]}.md"
                artifact.parent.mkdir(parents=True, exist_ok=True)
                artifact.write_text(
                    "# Run 审批产物\n\n本次文件写入已在隔离 workspace 中获批。\n",
                    encoding="utf-8",
                )
                yield {"type": "text", "content": "审批已通过，文件已写入隔离工作区。"}
                yield {
                    "type": "artifact",
                    "name": artifact.name,
                    "relative_path": str(artifact.relative_to(Path(agent_home))),
                    "content_type": "text/markdown",
                    "size": artifact.stat().st_size,
                }
            else:
                yield {"type": "text", "content": "已拒绝文件写入，本次运行未修改任何文件。"}
            return

        prompt = message or ""
        if "审批" in prompt or "写入" in prompt:
            self.pending[conversation_id] = prompt
            yield {"type": "text", "content": "我准备在隔离工作区写入一份运行报告。"}
            yield {
                "type": "hitl_required",
                "approval_id": f"approval-{run_id}",
                "title": "允许写入运行报告？",
                "description": "Agent 请求在 artifacts 目录创建一个 Markdown 文件。",
                "action": "write_file",
            }
            return
        if "表格" in prompt or "指标" in prompt:
            for text in ["我将本次运行数据", "投影为受信 A2UI 表格。"]:
                await asyncio.sleep(self.settings.stream_delay)
                yield {"type": "text", "content": text}
            yield {"type": "a2ui", "messages": [table_message(f"metrics-{run_id[:8]}")]}
            return
        response = (
            "工作台已连接。流式事件、会话快照与运行状态正在同一条链路中协同工作。"
            "你可以继续体验 A2UI 表格或文件写入审批。"
        )
        for token in response:
            await asyncio.sleep(self.settings.stream_delay)
            yield {"type": "text", "content": token}

    def cancel(self, profile, conversation_id: str) -> None:
        del profile
        self.pending.pop(conversation_id, None)

    async def delete_conversation(self, profile, conversation_id: str) -> None:
        del profile
        self.pending.pop(conversation_id, None)

    async def reconfigure(self, profile) -> None:
        del profile

    async def invalidate_profiles(self, profile_ids: set[str]) -> None:
        del profile_ids

    async def close_profile(self, profile_id: str) -> None:
        del profile_id

    async def context_usage(self, profile, conversation_id: str) -> dict | None:
        del profile, conversation_id
        return None

    async def close(self) -> None:
        self.pending.clear()


@dataclass
class _RuntimeEntry:
    agent_id: str
    config_hash: str
    runtime_revision: int
    provider_fingerprints: dict[str, str]
    a2ui_streams: dict[str, object] = field(default_factory=dict)


class OctopRuntime:
    """一个 HarnessAgentManager + 按 runtime/profile 隔离的懒加载 entries。"""

    def __init__(self, settings: Settings, providers: ProviderService | None = None):
        self.settings = settings
        self.providers = providers or ProviderService(settings.data_dir)
        self.projector = A2UIStreamProjector()
        self._manager = None
        self.entries: dict[str, _RuntimeEntry] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _manager_instance(self):
        if self._manager is None:
            from octop_harness import HarnessAgentManager

            self._manager = HarnessAgentManager(file_logging=False)
            # Manager 会在创建/重建 Agent 时再次应用自己的策略；必须设置显式策略，
            # 否则默认的 HITL 关闭会覆盖 Host 传入的 interrupt_on。
            setter = getattr(self._manager, "set_security_policy", None)
            if callable(setter):
                setter(security_policy())
        return self._manager

    def _lock(self, profile_id: str) -> asyncio.Lock:
        return self._locks[profile_id]

    @staticmethod
    def _protocol(protocol: str) -> tuple[str, str]:
        api_mode = "responses" if protocol == "openai-responses" else "chat_completions"
        return ("anthropic" if protocol == "anthropic-messages" else "openai"), api_mode

    def _provider_configs(self, profile) -> tuple[list[Any], dict[str, str], str | None, str]:
        from octop_harness import ModelConfig, ProviderConfig

        selected_provider = getattr(profile, "provider_id", None)
        selected_model = str(getattr(profile, "model", "") or "")

        if selected_provider:
            record = next((item for item in self.providers.list() if item.id == selected_provider), None)
            if record is None:
                raise RuntimeError(f"Provider {selected_provider} 不存在")
            api_key = self.providers.credentials.get(record.id)
            if not api_key:
                raise RuntimeError(f"Provider {record.name} 未保存 API Key")
            thinking = getattr(profile, "thinking", None)
            models = [self._model_config(meta, record.protocol, thinking) for meta in record.models]
            if not models:
                raise RuntimeError(f"Provider {record.name} 没有可用模型")
            protocol, _ = self._protocol(record.protocol)
            provider = ProviderConfig(
                id=record.id,
                name=record.name,
                base_url=record.base_url,
                api_key=api_key,
                protocol=protocol,
                headers=dict(record.default_headers),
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
                    "headers": provider.headers,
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
            base_url=self.settings.openai_base_url,
            api_key=self.settings.openai_api_key,
            protocol="openai",
            models=[ModelConfig(id=model, input=["text"], thinking=getattr(profile, "thinking", None))],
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

    def _provider_spec(self, profile):
        """兼容单 Provider 配置检查；Agent 配置只包含当前选中的 Provider。"""
        configs, _fingerprints, provider_id, model = self._provider_configs(profile)
        provider = (
            configs[0] if provider_id is None else next((item for item in configs if item.id == provider_id), None)
        )
        if provider is None:
            raise RuntimeError(f"Provider {provider_id} 未配置可用凭据")
        return provider, model

    def _model_config(self, meta, protocol: str, thinking: bool | None):
        from octop_harness import ModelConfig

        _, api_mode = self._protocol(protocol)
        return ModelConfig(
            id=meta.id,
            name=meta.display_name,
            input=list(meta.input_modalities),
            thinking=thinking if thinking is not None else meta.thinking,
            context_window=meta.context_window,
            max_output_tokens=meta.max_output_tokens,
            api_mode=api_mode,
        )

    def _build_request(self, profile) -> tuple[RuntimeRequest, list[Any], dict[str, str]]:
        if isinstance(profile, RuntimeRequest):
            raise TypeError("已持久化的 RuntimeRequest 不能重新推导 Provider 配置")
        workspace = str(Path(profile.workspace).resolve())
        agent_home = str(Path(profile.agent_home).resolve())
        configs, fingerprints, provider_id, model = self._provider_configs(profile)
        system_prompt = profile.prompt + "\n" + self.projector.prompt_snippet
        revision = max(1, int(getattr(profile, "runtime_revision", 1) or 1))
        digest = config_hash(
            {
                "runtime_id": str(profile.id),
                "workspace_id": profile.workspace_id,
                "workspace_dir": workspace,
                "agent_home": agent_home,
                "system_files_path": ".octop",
                "backend": {"type": "runtime_workspace_filesystem", "root_dir": workspace, "virtual_mode": True},
                "system_prompt": system_prompt,
                "memory_namespace": runtime_memory_namespace(str(profile.id)),
                "selected_provider": fingerprints.get(provider_id or configs[0].id),
                "security": security_snapshot(),
                "allowed_tools": list(ALLOWED_TOOL_NAMES),
                "runtime_revision": revision,
            }
        )
        request = RuntimeRequest(
            runtime_id=str(profile.id),
            workspace_id=str(profile.workspace_id),
            workspace_dir=workspace,
            agent_home=agent_home,
            system_prompt=system_prompt,
            provider_id=provider_id,
            model=model,
            thinking=getattr(profile, "thinking", None),
            runtime_revision=revision,
            config_hash=digest,
        )
        return request, configs, fingerprints

    def _agent_config(self, request: RuntimeRequest, providers: list[Any]):
        from octop_harness import HarnessAgentConfig

        default_model = request.model_ref or f"{providers[0].id}/{request.model}"
        config = HarnessAgentConfig(
            workspace_dir=Path(request.agent_home),
            name=request.runtime_id,
            system_files_path=".octop",
            system_prompt=request.system_prompt,
            backend=RuntimeWorkspaceBackend(
                root_dir=request.workspace_dir,
                virtual_mode=True,
                agent_home=request.agent_home,
            ),
            providers=providers,
            default_model=default_model,
            memory_namespace=runtime_memory_namespace(request.runtime_id),
            ask_user_enabled=True,
            web_search_tools=False,
            team_enabled=False,
            acp_delegate_enabled=False,
            mcp_server_configs={},
            subagents_path=None,
            subagents_auto_load=False,
            subagents=None,
            tools_disabled=frozenset(DISABLED_TOOL_NAMES),
        )
        return security_policy().apply_to_config(config)

    async def _ensure_agent(
        self,
        request: RuntimeRequest,
        providers: list[Any],
        fingerprints: dict[str, str],
    ) -> _RuntimeEntry:
        manager = self._manager_instance()
        existing = self.entries.get(request.runtime_id)
        if (
            existing is not None
            and existing.config_hash == request.config_hash
            and existing.runtime_revision == request.runtime_revision
        ):
            return existing

        await asyncio.to_thread(Path(request.workspace_dir).mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(Path(request.agent_home).mkdir, parents=True, exist_ok=True)
        if existing is not None:
            await manager.aremove_agent(request.runtime_id)
            self.entries.pop(request.runtime_id, None)
        config = self._agent_config(request, providers)
        entry = await manager.acreate_agent(config, agent_id=request.runtime_id)
        runtime_entry = _RuntimeEntry(
            agent_id=entry.agent_id,
            config_hash=request.config_hash,
            runtime_revision=request.runtime_revision,
            provider_fingerprints=dict(fingerprints),
        )
        self.entries[request.runtime_id] = runtime_entry
        logger.info(
            "runtime agent ready",
            extra={
                "event": "runtime.agent_ready",
                "context": {
                    "agent_id": runtime_entry.agent_id,
                    "runtime_id": request.runtime_id,
                    "workspace_id": request.workspace_id,
                    "provider_id": request.provider_id or "environment",
                    "model": request.model,
                    "runtime_revision": request.runtime_revision,
                    "config_hash": request.config_hash[:12],
                },
            },
        )
        return runtime_entry

    async def prepare_request(self, profile) -> RuntimeRequest:
        request, providers, fingerprints = self._build_request(profile)
        async with self._lock(request.runtime_id):
            await self._ensure_agent(request, providers, fingerprints)
        return request

    def request_from_run(self, run, profile) -> RuntimeRequest:
        system_prompt = profile.prompt + "\n" + self.projector.prompt_snippet
        return RuntimeRequest.from_run(run, profile, system_prompt)

    async def stream(self, profile, conversation_id, run_id, message, resume_decision):
        if isinstance(profile, RuntimeRequest):
            request = profile
            providers, fingerprints, _provider_id, _model = self._provider_configs(request)
        else:
            request, providers, fingerprints = self._build_request(profile)
        async with self._lock(request.runtime_id):
            entry = await self._ensure_agent(request, providers, fingerprints)
        manager = self._manager_instance()
        from octop_harness import ChatRequest

        if resume_decision:
            decisions = build_resume_decisions(resume_decision)
            chunks = manager.resume_hitl(entry.agent_id, conversation_id, decisions)
        else:
            chunks = manager.stream(
                entry.agent_id,
                ChatRequest(
                    messages=message or "",
                    thread_id=conversation_id,
                    user="local-user",
                    model=request.model_ref,
                    allowed_tools=list(ALLOWED_TOOL_NAMES),
                ),
            )
        processor = self.projector.generator.create_processor(
            {"1.0": {"supportedCatalogIds": self.projector.catalog_ids}}
        )
        a2ui_stream = entry.a2ui_streams.get(conversation_id)
        if a2ui_stream is None:
            a2ui_stream = processor.open_stream(after_rejected_block="continue")
            entry.a2ui_streams[conversation_id] = a2ui_stream
        async for chunk in chunks:
            if not isinstance(chunk, dict):
                content = getattr(chunk, "content", None)
                if content:
                    yield {"type": "text", "content": str(content)}
                continue
            chunk_type = chunk.get("type")
            if chunk_type == "reasoning":
                content = str(chunk.get("content", ""))
                if content:
                    yield {"type": "reasoning", "content": content}
            elif chunk_type == "token":
                content = str(chunk.get("content", ""))
                for part in a2ui_stream.feed(content):
                    projected = part_payload(part)
                    if projected["kind"] == "text":
                        yield {"type": "text", "content": projected["text"]}
                    elif projected["kind"] == "a2ui":
                        yield {"type": "a2ui", "messages": projected["messages"]}
                    else:
                        yield {"type": "a2ui_error", "message": projected["message"]}
            elif chunk_type == "hitl_required":
                normalized = normalize_hitl_event(chunk, fallback_id=run_id)
                # LangGraph 的 interrupt checkpoint 在流结束后才稳定；提前关闭会让
                # resume 从模型节点重跑并再次中断。这里先排空剩余快照再交给 Host。
                async for _remaining in chunks:
                    pass
                yield {
                    "type": "hitl_required",
                    **normalized["public"],
                    "risk": normalized["risk"],
                    "internal": normalized["internal"],
                    "action_payload": normalized["action_payload"],
                }
                return
            elif chunk_type in {"tool_started", "tool_completed", "tool_failed"}:
                yield {
                    "type": chunk_type.replace("_", "."),
                    "payload": {
                        "name": chunk.get("name") or chunk.get("tool_name") or "tool",
                        "status": chunk.get("status") or chunk_type,
                    },
                }
        for part in a2ui_stream.close():
            projected = part_payload(part)
            if projected["kind"] == "text":
                yield {"type": "text", "content": projected["text"]}
            elif projected["kind"] == "a2ui":
                yield {"type": "a2ui", "messages": projected["messages"]}
            else:
                yield {"type": "a2ui_error", "message": projected["message"]}
        entry.a2ui_streams.pop(conversation_id, None)

    def security_snapshot(self) -> dict:
        return security_snapshot()

    def cancel(self, profile, conversation_id: str) -> None:
        runtime_id = profile.runtime_id if isinstance(profile, RuntimeRequest) else str(profile.id)
        entry = self.entries.get(runtime_id)
        if entry is not None and self._manager is not None:
            self._manager.cancel(entry.agent_id, conversation_id)

    async def context_usage(self, profile, conversation_id: str) -> dict | None:
        request = await self.prepare_request(profile)
        entry = self.entries.get(request.runtime_id)
        if entry is None or self._manager is None:
            return None
        usage = await self._manager.get_context_usage(entry.agent_id, conversation_id)
        return usage.to_dict()

    async def delete_conversation(self, profile, conversation_id: str) -> None:
        runtime_id = profile.runtime_id if isinstance(profile, RuntimeRequest) else str(profile.id)
        entry = self.entries.get(runtime_id)
        if entry is None or self._manager is None:
            return
        agent_entry = self._manager.get_agent(entry.agent_id)
        checkpointer = getattr(agent_entry.agent, "checkpointer", None)
        delete = getattr(checkpointer, "adelete_thread", None)
        if delete is None:
            logger.warning("runtime checkpointer cannot delete thread=%s", conversation_id)
            return
        async with agent_entry.agent.checkpoint_activity(conversation_id):
            await delete(conversation_id)

    async def reconfigure(self, profile) -> None:
        await self.close_profile(str(profile.id))

    async def invalidate_profiles(self, profile_ids: set[str]) -> None:
        for profile_id in sorted(profile_ids):
            await self.close_profile(profile_id)

    async def close_profile(self, profile_id: str) -> None:
        async with self._lock(profile_id):
            entry = self.entries.pop(profile_id, None)
            if entry is not None:
                entry.a2ui_streams.clear()
                if self._manager is not None:
                    await self._manager.aremove_agent(entry.agent_id)

    async def close(self) -> None:
        if self._manager is not None:
            await self._manager.aclose()
            self._manager = None
        self.entries.clear()


def create_runtime(settings: Settings, providers: ProviderService | None = None) -> RuntimeAdapter:
    if settings.runtime == "fake":
        return FakeRuntime(settings)
    if settings.runtime == "octop":
        return OctopRuntime(settings, providers)
    raise ValueError(f"未知 SYNCore_RUNTIME: {settings.runtime}")
