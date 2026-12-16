from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from domain.policy import DISABLED_TOOL_NAMES
from runtime.octop.file_release import FileReleaseMiddleware
from runtime.octop.private_access import OctopPrivateAccess
from runtime_backend import RuntimeWorkspaceBackend
from runtime_request import RuntimeRequest
from security_policy import security_policy

logger = logging.getLogger("syncore.workbench.runtime")


@dataclass
class _RuntimeEntry:
    agent_id: str
    config_hash: str
    runtime_revision: int
    provider_fingerprints: dict[str, str]
    allow_shell: bool = False
    memory_namespace: str = ""
    a2ui_streams: dict[str, object] = field(default_factory=dict)


class AgentFactory:
    """Octop manager、Agent 配置与按 runtime 隔离的生命周期。"""

    def __init__(self, observability):
        self.observability = observability
        self.manager = None
        self.entries: dict[str, _RuntimeEntry] = {}
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.ask_expert_backend = None
        self.shell_backend = None

    def bind_ask_expert_backend(self, backend) -> None:
        """绑定 Host 受控子调用 port；已有 Agent 在后续 ensure_agent 时按配置重建。"""

        self.ask_expert_backend = backend

    def bind_shell_backend(self, backend) -> None:
        self.shell_backend = backend

    def manager_instance(self):
        if self.manager is None:
            from octop_harness import HarnessAgentManager

            self.manager = HarnessAgentManager(file_logging=False)
            # Manager 会在创建/重建 Agent 时再次应用自己的策略；必须设置显式策略，
            # 否则默认的 HITL 关闭会覆盖 Host 传入的 interrupt_on。
            setter = getattr(self.manager, "set_security_policy", None)
            if callable(setter):
                setter(security_policy())
        return self.manager

    def lock(self, runtime_id: str) -> asyncio.Lock:
        return self.locks[runtime_id]

    def agent_config(self, request: RuntimeRequest, providers: list[Any]):
        from octop_harness import HarnessAgentConfig

        custom_tools = []
        if request.allow_ask_expert and self.ask_expert_backend is not None:
            from runtime.octop.ask_expert import build_ask_expert_tool

            custom_tools.append(build_ask_expert_tool(self.ask_expert_backend))
        if request.allow_shell and self.shell_backend is not None:
            from runtime.octop.shell import build_shell_tool

            custom_tools.append(build_shell_tool(self.shell_backend))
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
            memory_namespace=request.resolved_memory_namespace,
            ask_user_enabled=True,
            web_search_tools=False,
            team_enabled=False,
            acp_delegate_enabled=False,
            mcp_server_configs={},
            subagents_path=None,
            subagents_auto_load=False,
            subagents=None,
            tools_disabled=frozenset(DISABLED_TOOL_NAMES),
            tools=custom_tools or None,
            middleware=[FileReleaseMiddleware()],
        )
        return security_policy().apply_to_config(config)

    async def ensure_agent(
        self,
        request: RuntimeRequest,
        providers: list[Any],
        fingerprints: dict[str, str],
    ) -> _RuntimeEntry:
        manager = self.manager_instance()
        existing = self.entries.get(request.runtime_id)
        if (
            existing is not None
            and existing.config_hash == request.config_hash
            and existing.allow_shell == request.allow_shell
            and existing.runtime_revision == request.runtime_revision
            and (not existing.memory_namespace or existing.memory_namespace == request.resolved_memory_namespace)
        ):
            return existing

        await asyncio.to_thread(Path(request.workspace_dir).mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(Path(request.agent_home).mkdir, parents=True, exist_ok=True)
        if existing is not None:
            await manager.aremove_agent(request.runtime_id)
            self.entries.pop(request.runtime_id, None)
        config = self.agent_config(request, providers)
        agent_entry = await manager.acreate_agent(config, agent_id=request.runtime_id)
        # HarnessAgent 的文件捕获默认绑定 agent_home，而 Host 把工具根挂到 Workspace；
        # 不校正会让 pop_file_changes 的绝对路径无法快照。仅替换捕获视图，不改
        # agent 的 checkpoint/memory 工作目录。
        agent = manager.get_agent(agent_entry.agent_id).agent
        self.observability.bind_agent(agent)
        OctopPrivateAccess.bind_file_capture(agent, request.workspace_dir)
        entry = _RuntimeEntry(
            agent_id=agent_entry.agent_id,
            config_hash=request.config_hash,
            runtime_revision=request.runtime_revision,
            provider_fingerprints=dict(fingerprints),
            allow_shell=request.allow_shell,
            memory_namespace=request.resolved_memory_namespace,
        )
        self.entries[request.runtime_id] = entry
        logger.info(
            "runtime agent ready",
            extra={
                "event": "runtime.agent_ready",
                "context": {
                    "agent_id": entry.agent_id,
                    "runtime_id": request.runtime_id,
                    "workspace_id": request.workspace_id,
                    "provider_id": request.provider_id or "environment",
                    "model": request.model,
                    "runtime_revision": request.runtime_revision,
                    "config_hash": request.config_hash[:12],
                },
            },
        )
        return entry

    def cancel(self, entry: _RuntimeEntry, conversation_id: str) -> None:
        if self.manager is not None:
            self.manager.cancel(entry.agent_id, conversation_id)

    async def context_usage(self, entry: _RuntimeEntry, conversation_id: str) -> dict | None:
        if self.manager is None:
            return None
        usage = await self.manager.get_context_usage(entry.agent_id, conversation_id)
        return usage.to_dict()

    async def close_runtime(self, runtime_id: str) -> None:
        async with self.lock(runtime_id):
            entry = self.entries.pop(runtime_id, None)
            if entry is not None:
                entry.a2ui_streams.clear()
                if self.manager is not None:
                    await self.manager.aremove_agent(entry.agent_id)

    async def close(self) -> None:
        if self.manager is not None:
            await self.manager.aclose()
            self.manager = None
        self.entries.clear()
