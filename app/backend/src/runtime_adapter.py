from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from a2ui_projector import A2UIStreamProjector, part_payload
from approval_actions import (
    ALLOWED_TOOL_NAMES,
    DISABLED_TOOL_NAMES,
    build_resume_decisions,
    normalize_hitl_event,
    security_policy,
    security_snapshot,
)
from artifacts import build_artifact_events
from config import Settings
from errors import ValidationError, WorkbenchError
from observability import DisabledObservability
from providers import ProviderService, normalize_base_url
from reasoning import apply_reasoning_level, resolve_reasoning_level
from runtime_backend import RuntimeWorkspaceBackend
from runtime_events import ToolEventProjector, UsageEventProjector
from runtime_fake import FakeRuntime
from runtime_port import RuntimeAdapter
from runtime_request import RuntimeRequest, config_hash, runtime_memory_namespace

logger = logging.getLogger("syncore.workbench.runtime")


@dataclass
class _RuntimeEntry:
    agent_id: str
    config_hash: str
    runtime_revision: int
    provider_fingerprints: dict[str, str]
    a2ui_streams: dict[str, object] = field(default_factory=dict)


class OctopRuntime:
    """一个 HarnessAgentManager + 按 runtime/profile 隔离的懒加载 entries。"""

    def __init__(self, settings: Settings, providers: ProviderService | None = None, observability=None):
        self.settings = settings
        self.observability = observability or DisabledObservability()
        if providers is None:
            from migrations_runner import run_migrations
            from secret_store import SecretStore
            from store import WorkbenchStore

            settings.ensure_data_dir()
            run_migrations(settings.resolved_database_url)
            store = WorkbenchStore(settings.resolved_database_url, settings.data_dir)
            providers = ProviderService(
                store,
                SecretStore(settings.data_dir, mode=settings.secret_store, environment=settings.environment),
            )
        self.providers = providers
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
            record = self.providers.get(selected_provider)
            bundle = self.providers.secret_bundle(record.id)
            api_key = bundle.get("api_key")
            if not api_key:
                raise RuntimeError(f"Provider {record.name} 未保存 API Key")
            headers = self.providers.resolved_headers(record.id)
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
            # 未知输入能力在存储与 UI 中保持 unknown；运行时协议必须提供至少一种模态。
            input=list(meta.input_modalities) or ["text"],
            thinking=thinking if thinking is not None else meta.thinking,
            context_window=meta.context_window,
            max_output_tokens=meta.max_output_tokens,
            api_mode=api_mode,
        )

    def _resolve_reasoning_level(self, profile) -> str | None:
        requested = getattr(profile, "reasoning_level", None)
        selected_provider = getattr(profile, "provider_id", None)
        if not selected_provider:
            if requested is not None:
                raise ValidationError("reasoning_level_unsupported", "环境 Provider 未声明 Reasoning 支持档位")
            return None
        selected_model = str(getattr(profile, "model", "") or "")
        record = self.providers.get(selected_provider)
        meta = next((item for item in record.models if item.id == selected_model), None)
        if meta is None:
            raise ValueError(f"Provider {record.name} 中不存在模型 {selected_model}")
        return resolve_reasoning_level(meta, requested)

    def _build_request(self, profile) -> tuple[RuntimeRequest, list[Any], dict[str, str]]:
        if isinstance(profile, RuntimeRequest):
            raise TypeError("已持久化的 RuntimeRequest 不能重新推导 Provider 配置")
        workspace = str(Path(profile.workspace).resolve())
        agent_home = str(Path(profile.agent_home).resolve())
        configs, fingerprints, provider_id, model = self._provider_configs(profile)
        a2ui_enabled = bool(getattr(profile, "a2ui_enabled", True))
        system_prompt = profile.prompt
        if a2ui_enabled:
            system_prompt += "\n" + self.projector.prompt_snippet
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
                "a2ui_enabled": a2ui_enabled,
                "reasoning_level": self._resolve_reasoning_level(profile),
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
            a2ui_enabled=a2ui_enabled,
            reasoning_level=self._resolve_reasoning_level(profile),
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
        # HarnessAgent 的文件捕获默认绑定 agent_home，而 Host 把工具根挂到 Workspace；
        # 不校正会让 pop_file_changes 的绝对路径无法快照。仅替换捕获视图，不改
        # agent 的 checkpoint/memory 工作目录。
        agent = manager.get_agent(entry.agent_id).agent
        self.observability.bind_agent(agent)
        capture = getattr(agent, "_file_capture", None)
        if capture is not None and hasattr(capture, "_workspace"):
            from octop_harness.backends.workspace import BackendWorkspace

            capture._workspace = BackendWorkspace(
                agent.backend,
                request.workspace_dir,
                system_files_path=".octop",
            )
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
        system_prompt = profile.prompt
        if bool(run.a2ui_enabled):
            system_prompt += "\n" + self.projector.prompt_snippet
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

        if providers:
            provider = (
                providers[0]
                if request.provider_id is None
                else next(item for item in providers if item.id == request.provider_id)
            )
            model = provider.get_model(request.model)
            if model is None:
                raise RuntimeError(f"Provider {provider.name} 中不存在模型 {request.model}")
            model_factory = getattr(manager.get_agent(entry.agent_id).agent, "model_factory", None)
            if model_factory is not None:
                chat_model = model_factory.get_chat_model(f"{provider.id}/{model.id}")
                apply_reasoning_level(chat_model, provider.protocol, model.api_mode, request.reasoning_level)
        elif request.reasoning_level is not None:
            raise RuntimeError("无法应用 reasoning_level：缺少 Provider 配置")

        if resume_decision:
            decisions = build_resume_decisions(resume_decision)
            chunks = manager.resume_hitl(entry.agent_id, conversation_id, decisions)
        else:
            chat_request = ChatRequest(
                messages=message or "",
                thread_id=conversation_id,
                user="local-user",
                source="workbench",
                model=request.model_ref,
                allowed_tools=list(ALLOWED_TOOL_NAMES),
            )
            chat_request = self.observability.annotate(
                chat_request,
                run_context=request.run_context,
                runtime_request=request,
            )
            chunks = manager.stream(entry.agent_id, chat_request)
        a2ui_stream = None
        if request.a2ui_enabled:
            processor = self.projector.generator.create_processor(
                {"1.0": {"supportedCatalogIds": self.projector.catalog_ids}}
            )
            a2ui_stream = entry.a2ui_streams.get(conversation_id)
            if a2ui_stream is None:
                a2ui_stream = processor.open_stream(after_rejected_block="continue")
                entry.a2ui_streams[conversation_id] = a2ui_stream
        tool_events = ToolEventProjector()
        usage_events = UsageEventProjector()
        hitl_event: dict[str, Any] | None = None
        completed = False

        def a2ui_parts(parts):
            for part in parts:
                projected = part_payload(part)
                if projected["kind"] == "text":
                    yield {"type": "text", "content": projected["text"]}
                elif projected["kind"] == "a2ui":
                    yield {"type": "a2ui", "messages": projected["messages"]}
                else:
                    yield {"type": "a2ui_error", "message": projected["message"]}

        try:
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
                    if a2ui_stream is None:
                        if content:
                            yield {"type": "text", "content": content}
                    else:
                        for event in a2ui_parts(a2ui_stream.feed(content)):
                            yield event
                elif chunk_type == "tool_call_chunk":
                    for event in tool_events.feed_chunk(chunk):
                        yield event
                elif chunk_type == "tool_result":
                    messages = chunk.get("messages")
                    if isinstance(messages, dict):
                        messages = [messages]
                    for event in tool_events.finish_result(list(messages or [])):
                        yield event
                elif chunk_type == "usage":
                    usage = usage_events.add(chunk)
                    if usage is not None:
                        yield {"type": "usage", "payload": usage}
                elif chunk_type == "hitl_required":
                    normalized = normalize_hitl_event(chunk, fallback_id=run_id)
                    # LangGraph 的 interrupt checkpoint 在流结束后才稳定；提前关闭会让
                    # resume 从模型节点重跑并再次中断。这里先排空剩余快照再交给 Host。
                    async for remaining in chunks:
                        if not isinstance(remaining, dict):
                            continue
                        remaining_type = remaining.get("type")
                        if remaining_type == "usage":
                            usage = usage_events.add(remaining)
                            if usage is not None:
                                yield {"type": "usage", "payload": usage}
                        elif remaining_type == "tool_call_chunk":
                            for event in tool_events.feed_chunk(remaining):
                                yield event
                        elif remaining_type == "tool_result":
                            messages = remaining.get("messages")
                            if isinstance(messages, dict):
                                messages = [messages]
                            for event in tool_events.finish_result(list(messages or [])):
                                yield event
                    hitl_event = {
                        "type": "hitl_required",
                        **normalized["public"],
                        "risk": normalized["risk"],
                        "internal": normalized["internal"],
                        "action_payload": normalized["action_payload"],
                    }
                    break
            if hitl_event is not None:
                yield hitl_event
                return
            for event in tool_events.close():
                yield event
            if a2ui_stream is not None:
                for event in a2ui_parts(a2ui_stream.close()):
                    yield event
            agent_entry = manager.get_agent(entry.agent_id)
            pop_changes = getattr(agent_entry.agent, "pop_file_changes", None)
            changes = pop_changes(conversation_id) if callable(pop_changes) else []
            for artifact in build_artifact_events(request.workspace_dir, request.agent_home, changes):
                yield artifact
            completed = True
        finally:
            if a2ui_stream is not None and hitl_event is None:
                entry.a2ui_streams.pop(conversation_id, None)
            if not completed and hitl_event is None:
                agent_entry = manager.get_agent(entry.agent_id)
                discard_changes = getattr(agent_entry.agent, "discard_file_changes", None)
                if callable(discard_changes):
                    discard_changes(conversation_id)
            # 成功、异常、取消与 HITL 暂停都在生成器关闭时结算本轮观测数据；
            # flush 失败由 observability 自行降级，不能改变 Run 终态。
            await self.observability.flush(run_id)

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

    @staticmethod
    def _delete_persisted_checkpoint_thread(agent_home: str | Path, conversation_id: str) -> None:
        """Runtime 未加载时直接按 LangGraph 公共 Saver 契约清理 checkpoint。

        真实 Provider 凭据只影响模型调用，不应成为删除历史的前提。工作台仍先检查
        数据库是否存在 checkpoint 表，避免把 memory-only SQLite 误当成 checkpoint。
        """
        system_dir = Path(agent_home).resolve() / ".octop"
        try:
            for filename in ("checkpoints.sqlite", "memory.sqlite"):
                database = system_dir / filename
                if not database.is_file():
                    continue
                with contextlib.closing(sqlite3.connect(database)) as connection:
                    tables = {
                        str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                    }
                    if "checkpoints" not in tables:
                        continue
                    from langgraph.checkpoint.sqlite import SqliteSaver

                    with connection:
                        SqliteSaver(connection).delete_thread(conversation_id)
        except (OSError, sqlite3.Error) as exc:
            raise WorkbenchError(
                "runtime_checkpoint_delete_failed",
                "删除 Runtime checkpoint 失败，Host 记录保留以便重试",
                409,
            ) from exc

    async def delete_conversation(self, profile, conversation_id: str) -> None:
        """调用 Octop 公共 checkpoint 删除契约；运行时未加载时清理磁盘 checkpoint。"""
        if isinstance(profile, RuntimeRequest):
            request = profile
        else:
            runtime_id = str(profile.id)
            entry = self.entries.get(runtime_id)
            if entry is None or self._manager is None:
                await asyncio.to_thread(
                    self._delete_persisted_checkpoint_thread,
                    profile.agent_home,
                    conversation_id,
                )
                return
            request = await self.prepare_request(profile)
        runtime_id = request.runtime_id
        entry = self.entries.get(runtime_id)
        if entry is None or self._manager is None:
            await asyncio.to_thread(
                self._delete_persisted_checkpoint_thread,
                request.agent_home,
                conversation_id,
            )
            return
        agent_entry = self._manager.get_agent(entry.agent_id)
        agent = agent_entry.agent
        delete = getattr(agent, "adelete_thread", None)
        try:
            if callable(delete):
                # 1.0.14 的公共入口负责 checkpoint_activity、文件快照清理和支持性判定。
                await delete(conversation_id)
                return
            checkpointer = getattr(agent, "checkpointer", None)
            fallback = getattr(checkpointer, "adelete_thread", None)
            if not callable(fallback):
                raise NotImplementedError("runtime agent/checkpointer 不支持 adelete_thread")
            async with agent.checkpoint_activity(conversation_id):
                await fallback(conversation_id)
        except NotImplementedError as exc:
            logger.warning(
                "runtime cannot delete checkpoint thread; host row kept",
                extra={
                    "event": "runtime.checkpoint_delete_unsupported",
                    "context": {"run_id": None, "conversation_id": conversation_id, "agent_id": entry.agent_id},
                },
            )
            raise WorkbenchError(
                "runtime_checkpoint_delete_unsupported",
                "Runtime 不支持删除该 Conversation 的 checkpoint，Host 记录未删除",
                409,
            ) from exc
        except WorkbenchError:
            raise
        except Exception as exc:
            logger.warning(
                "runtime checkpoint delete failed; host row kept",
                extra={
                    "event": "runtime.checkpoint_delete_failed",
                    "context": {
                        "conversation_id": conversation_id,
                        "agent_id": entry.agent_id,
                        "error_type": type(exc).__name__,
                    },
                },
            )
            raise WorkbenchError(
                "runtime_checkpoint_delete_failed",
                "删除 Runtime checkpoint 失败，Host 记录保留以便重试",
                409,
            ) from exc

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
        try:
            if self._manager is not None:
                await self._manager.aclose()
                self._manager = None
            self.entries.clear()
        finally:
            await self.observability.flush()


def create_runtime(
    settings: Settings,
    providers: ProviderService | None = None,
    observability=None,
) -> RuntimeAdapter:
    if settings.runtime == "fake":
        return FakeRuntime(settings)
    if settings.runtime == "octop":
        return OctopRuntime(settings, providers, observability)
    raise ValueError(f"未知 SYNCore_RUNTIME: {settings.runtime}")
