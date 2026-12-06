from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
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
    public_tool_content_summary,
    public_tool_parameters,
    public_tool_paths,
    public_tool_result_summary,
    resume_decision_value,
    security_policy,
    security_snapshot,
)
from artifacts import build_artifact_events
from config import Settings
from errors import WorkbenchError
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


_USAGE_KEYS = (
    "input_tokens",
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
    "total_tokens",
)


def _message_value(message, key: str, default=None):
    if isinstance(message, dict):
        return message.get(key, default)
    return getattr(message, key, default)


class UsageEventProjector:
    """把真实 Octop usage chunk 归一为可持久化桶，并按 call_id 去重。"""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def add(self, event: dict[str, Any]) -> dict[str, Any] | None:
        raw = event.get("usage")
        if not isinstance(raw, dict):
            return None
        normalized: dict[str, int] = {}
        for key in _USAGE_KEYS:
            value = raw.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                continue
            normalized[key] = value
        if not normalized:
            return None
        call_id = event.get("call_id")
        if isinstance(call_id, str) and call_id:
            if call_id in self._seen:
                return None
            self._seen.add(call_id)
            normalized["call_id"] = call_id
        model = event.get("model")
        if isinstance(model, str) and model:
            normalized["model"] = model
        return normalized


class ToolEventProjector:
    """按 call id/index 聚合分片参数，并在真实 tool_result 后结算。"""

    def __init__(self) -> None:
        self._pending: list[dict[str, Any]] = []
        self._settled: set[str] = set()

    @staticmethod
    def _parse_arguments(raw: str) -> tuple[dict[str, Any] | None, bool]:
        text = raw.strip()
        if not text:
            return {}, True
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            return None, False
        return (value, True) if isinstance(value, dict) else (None, False)

    def _find(self, call_id: str, index: int | None, name: str, *, fallback: bool = False) -> dict[str, Any] | None:
        if call_id:
            for item in self._pending:
                if item["id"] == call_id:
                    return item
        if index is not None:
            for item in self._pending:
                if item["index"] == index and (not call_id or not item["id"]):
                    return item
        if name:
            for item in self._pending:
                if item["name"] == name:
                    return item
        return self._pending[0] if fallback and self._pending else None

    def _started_event(self, item: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "tool_call_id": item["id"] or f"index:{item['index']}",
            "name": item["name"] or "tool",
            "index": item["index"],
            "status": "started",
            "arguments": public_tool_parameters(args),
            "paths": public_tool_paths(args),
            "content_summary": public_tool_content_summary(args),
            "duration_ms": 0,
        }
        return {"type": "tool.started", "payload": payload}

    def _failed_event(
        self,
        item: dict[str, Any],
        error_code: str,
        *,
        result: Any = None,
        args: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "tool_call_id": item["id"] or f"index:{item['index']}",
            "name": item["name"] or "tool",
            "index": item["index"],
            "status": "failed",
            "arguments": public_tool_parameters(args or {}),
            "paths": public_tool_paths(args or {}),
            "content_summary": public_tool_content_summary(args or {}),
            "result_summary": public_tool_result_summary(result),
            "duration_ms": max(0, int((time.monotonic() - item["started_at"]) * 1000)),
            "error_code": error_code,
        }
        return {"type": "tool.failed", "payload": payload}

    def feed_chunk(self, chunk: dict[str, Any]) -> list[dict[str, Any]]:
        call_id = str(chunk.get("id") or "")
        index_raw = chunk.get("index", 0)
        index = index_raw if isinstance(index_raw, int) else 0
        name = str(chunk.get("name") or "")
        item = self._find(call_id, index, "")
        created = item is None
        if created:
            item = {
                "id": call_id,
                "index": index,
                "name": name,
                "args": "",
                "started_at": time.monotonic(),
                "started": False,
            }
            self._pending.append(item)
        if call_id and not item["id"]:
            item["id"] = call_id
        if name and not item["name"]:
            item["name"] = name
        item["args"] += str(chunk.get("args") or "")
        events: list[dict[str, Any]] = []
        if not item["started"] and item["name"]:
            args, valid = self._parse_arguments(item["args"])
            if valid:
                item["started"] = True
                events.append(self._started_event(item, args or {}))
        return events

    def finish_result(self, messages: list[Any]) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for message in messages:
            call_id = str(_message_value(message, "tool_call_id", "") or "")
            name = str(_message_value(message, "name", "") or "")
            if call_id and call_id in self._settled:
                continue
            item = self._find(call_id, None, name, fallback=True)
            if item is None:
                item = {
                    "id": call_id,
                    "index": 0,
                    "name": name,
                    "args": "",
                    "started_at": time.monotonic(),
                    "started": False,
                }
                self._pending.append(item)
            args, valid = self._parse_arguments(item["args"])
            if not valid:
                events.append(self._failed_event(item, "tool_arguments_invalid"))
                if item["id"]:
                    self._settled.add(item["id"])
                self._pending.remove(item)
                continue
            if not item["started"]:
                item["started"] = True
                events.append(self._started_event(item, args or {}))
            status = str(_message_value(message, "status", "success") or "success")
            content = _message_value(message, "content", "")
            if status in {"error", "failed"}:
                events.append(self._failed_event(item, "tool_error", result=content, args=args))
            else:
                payload = {
                    "tool_call_id": item["id"] or f"index:{item['index']}",
                    "name": item["name"] or "tool",
                    "index": item["index"],
                    "status": "completed",
                    "arguments": public_tool_parameters(args or {}),
                    "paths": public_tool_paths(args or {}),
                    "content_summary": public_tool_content_summary(args or {}),
                    "result_summary": public_tool_result_summary(content),
                    "duration_ms": max(0, int((time.monotonic() - item["started_at"]) * 1000)),
                }
                events.append({"type": "tool.completed", "payload": payload})
            if item["id"]:
                self._settled.add(item["id"])
            self._pending.remove(item)
        return events

    def close(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for item in list(self._pending):
            events.append(self._failed_event(item, "tool_incomplete"))
        self._pending.clear()
        return events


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
        a2ui_enabled=bool(getattr(profile, "a2ui_enabled", True)),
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
        a2ui_enabled = (
            profile.a2ui_enabled
            if isinstance(profile, RuntimeRequest)
            else bool(getattr(profile, "a2ui_enabled", True))
        )
        if resume_decision:
            self.pending.pop(conversation_id, None)
            if resume_decision_value(resume_decision)["decision"] == "approve":
                workspace = Path(profile.workspace_dir if isinstance(profile, RuntimeRequest) else profile.workspace)
                artifact = workspace / "artifacts" / f"run-{run_id[:8]}.md"
                artifact.parent.mkdir(parents=True, exist_ok=True)
                body = "# Run 审批产物\n\n本次文件写入已在隔离 workspace 中获批。\n"
                artifact.write_text(body, encoding="utf-8")
                yield {"type": "text", "content": "审批已通过，文件已写入隔离工作区。"}
                yield {
                    "type": "artifact",
                    "name": artifact.name,
                    "root_kind": "workspace",
                    "relative_path": artifact.relative_to(workspace).as_posix(),
                    "content_type": "text/markdown",
                    "size": len(body.encode("utf-8")),
                    "content_hash": hashlib.sha256(body.encode("utf-8")).hexdigest(),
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
            if not a2ui_enabled:
                for text in ["当前 Workspace 未启用 A2UI，", "本次运行数据以普通文本返回。"]:
                    await asyncio.sleep(self.settings.stream_delay)
                    yield {"type": "text", "content": text}
                return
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
        """调用 Octop 公共 checkpoint 删除契约；任何不支持/失败都向 Host 抛出，不能假成功。"""
        request = profile if isinstance(profile, RuntimeRequest) else await self.prepare_request(profile)
        runtime_id = request.runtime_id
        entry = self.entries.get(runtime_id)
        if entry is None or self._manager is None:
            raise WorkbenchError(
                "runtime_checkpoint_delete_failed",
                "Runtime 尚未加载，无法确认 checkpoint 已删除",
                409,
            )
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
