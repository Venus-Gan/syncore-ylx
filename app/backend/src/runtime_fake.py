from __future__ import annotations

import asyncio
import hashlib
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from a2ui_projector import table_message
from application.runs.ports import AskExpertContext, file_release, stop_requested
from approval_actions import resume_decision_value
from config import Settings
from domain.run_attempts import Checkpoint
from domain.side_effect import file_arguments_hash
from errors import WorkbenchError
from runtime_events import tool_started_payload
from runtime_request import RuntimeRequest, config_hash, runtime_memory_namespace


def _fake_request(expert, *, toolchain_manifest_hash: str | None = None) -> RuntimeRequest:
    if isinstance(expert, RuntimeRequest):
        return expert
    workspace = str(Path(expert.workspace).resolve())
    agent_home = str(Path(expert.agent_home).resolve())
    runtime_id = str(expert.id)
    memory_namespace = str(getattr(expert, "memory_namespace", "") or runtime_memory_namespace(runtime_id))
    payload = {
        "runtime_id": runtime_id,
        "workspace_id": getattr(expert, "workspace_id", runtime_id),
        "scope_kind": str(getattr(expert, "scope_kind", "workspace")),
        "scope_id": str(getattr(expert, "scope_id", runtime_id)),
        "workspace": workspace,
        "agent_home": agent_home,
        "prompt": getattr(expert, "prompt", ""),
        "provider_id": getattr(expert, "provider_id", None),
        "model": getattr(expert, "model", ""),
        "thinking": getattr(expert, "thinking", None),
        "runtime_revision": max(1, int(getattr(expert, "runtime_revision", 1) or 1)),
        "a2ui_enabled": bool(getattr(expert, "a2ui_enabled", True)),
        "reasoning_level": getattr(expert, "reasoning_level", None),
        "memory_namespace": memory_namespace,
    }
    if toolchain_manifest_hash:
        payload["toolchain_manifest_hash"] = toolchain_manifest_hash
    digest = config_hash(payload)
    return RuntimeRequest(
        runtime_id=runtime_id,
        workspace_id=getattr(expert, "workspace_id", runtime_id),
        workspace_dir=workspace,
        agent_home=agent_home,
        system_prompt=getattr(expert, "prompt", ""),
        provider_id=getattr(expert, "provider_id", None),
        model=getattr(expert, "model", ""),
        thinking=getattr(expert, "thinking", None),
        runtime_revision=max(1, int(getattr(expert, "runtime_revision", 1) or 1)),
        config_hash=digest,
        a2ui_enabled=bool(getattr(expert, "a2ui_enabled", True)),
        reasoning_level=getattr(expert, "reasoning_level", None),
        memory_namespace=memory_namespace,
    )


class FakeRuntime:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.pending: dict[str, str] = {}
        self.checkpoints: dict[tuple[str, str], Checkpoint] = {}
        self.ask_expert_backend = None

    def bind_ask_expert_backend(self, backend) -> None:
        self.ask_expert_backend = backend

    async def prepare_request(
        self,
        expert,
        *,
        toolchain_manifest_hash: str | None = None,
    ) -> RuntimeRequest:
        return _fake_request(expert, toolchain_manifest_hash=toolchain_manifest_hash)

    def request_from_run(self, run, expert, system_prompt: str | None = None) -> RuntimeRequest:
        if system_prompt is None:
            # 兼容直接调用适配器的旧测试；执行循环始终显式传 Snapshot 值。
            base = _fake_request(expert)
            system_prompt = base.system_prompt
        elif not system_prompt:
            raise WorkbenchError(
                "execution_snapshot_prompt_missing",
                "ExecutionSnapshot 缺少冻结 prompt，拒绝回退 live Expert",
                500,
            )
        return RuntimeRequest.from_run(run, expert, system_prompt)

    async def checkpoint(self, runtime_id: str, thread_id: str) -> Checkpoint | None:
        return self.checkpoints.get((runtime_id, thread_id))

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        runtime_id = getattr(expert, "runtime_id", None)
        key = (runtime_id, conversation_id)
        previous = self.checkpoints.pop(key, None)
        expected = getattr(resume_decision, "checkpoint", None)
        if expected is not None and expected != previous:
            raise WorkbenchError("resume_checkpoint_changed", "断点已变化")
        self._write_fake_checkpoint(expert, conversation_id, run_id)
        a2ui_enabled = (
            expert.a2ui_enabled if isinstance(expert, RuntimeRequest) else bool(getattr(expert, "a2ui_enabled", True))
        )
        if resume_decision:
            self.pending.pop(conversation_id, None)
            if resume_decision_value(resume_decision)["decision"] == "approve":
                workspace = Path(expert.workspace_dir if isinstance(expert, RuntimeRequest) else expert.workspace)
                artifact = workspace / "artifacts" / f"run-{run_id[:8]}.md"
                release = file_release.get()
                if release is None:
                    raise WorkbenchError("approval_target_mismatch", "缺少文件工具放行上下文")
                await release(
                    conversation_id,
                    tool_started_payload("write_file", f"approval-{run_id}", {}),
                    file_arguments_hash({}),
                )
                artifact.parent.mkdir(parents=True, exist_ok=True)
                body = "# Run 审批产物\n\n本次文件写入已在隔离 workspace 中获批。\n"
                artifact.write_text(body, encoding="utf-8")
                yield {
                    "type": "tool.completed",
                    "payload": {"name": "write_file", "tool_call_id": f"approval-{run_id}"},
                }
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
        if "模拟 Provider 401" in prompt:
            raise RuntimeError("Error code: 401 - Invalid API key")
        if isinstance(expert, RuntimeRequest) and expert.allow_ask_expert and prompt.startswith("ASK_EXPERT:"):
            workspace_expert_id = prompt.partition(":")[2].strip()
            async for event in self._ask_expert_events(expert, conversation_id, run_id, workspace_expert_id):
                yield event
            return
        if "审批" in prompt or "写入" in prompt:
            self.pending[conversation_id] = prompt
            if runtime_id:
                self.checkpoints[key] = Checkpoint(
                    conversation_id,
                    "",
                    uuid4().hex,
                    "fake-graph-1",
                    "fake-1",
                    config_hash({"run": run_id, "prompt": prompt}),
                )
            yield {"type": "text", "content": "我准备在隔离工作区写入一份运行报告。"}
            yield {
                "type": "hitl_required",
                "approval_id": f"approval-{run_id}",
                "checkpoint": self.checkpoints.get(key),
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
            if stop_requested():
                return
            yield {"type": "text", "content": token}

    def _write_fake_checkpoint(self, expert, conversation_id: str, run_id: str) -> None:
        """E2E 专用：在真实 runtime Home 的 .octop 下写可查询的 checkpoint 行。"""
        if os.environ.get("SYNCORE_FAKE_CHECKPOINTS") != "1":
            return
        home = Path(str(getattr(expert, "agent_home", "")))
        if not home.is_absolute():
            return
        database_path = home / ".octop" / "checkpoints.sqlite"
        database_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        runtime_id = str(getattr(expert, "runtime_id", getattr(expert, "id", "")))
        attempt_id = getattr(expert, "event_attempt_id", None) or ""
        # 显式 close：Windows 上 sqlite3.connect 的 with 只提交事务、不关闭连接，
        # 残留句柄会让随后删除/隔离 runtime Home 时报 WinError 32。
        connection = sqlite3.connect(database_path)
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS fake_checkpoints ("
                "run_id TEXT NOT NULL, conversation_id TEXT NOT NULL, runtime_id TEXT NOT NULL, "
                "attempt_id TEXT NOT NULL, created_at TEXT NOT NULL, "
                "PRIMARY KEY (run_id, attempt_id))"
            )
            connection.execute(
                "INSERT OR REPLACE INTO fake_checkpoints "
                "(run_id, conversation_id, runtime_id, attempt_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (run_id, conversation_id, runtime_id, attempt_id, datetime.now(UTC).isoformat()),
            )
            connection.commit()
        finally:
            connection.close()

    async def _ask_expert_events(
        self,
        expert: RuntimeRequest,
        conversation_id: str,
        run_id: str,
        workspace_expert_id: str,
    ):
        """E2E/本地演示用受控子调用：只通过 Host 的 ask_expert port，不伪造调用事实。"""
        yield {
            "type": "tool.started",
            "payload": {
                "tool_call_id": "fake-ask-expert",
                "name": "ask_expert",
                "index": 0,
                "status": "started",
                "arguments": {"workspace_expert_id": workspace_expert_id, "task": "复核方案"},
                "paths": [],
                "content_summary": "复核方案",
                "duration_ms": 0,
            },
        }
        if self.ask_expert_backend is None:
            yield {
                "type": "tool.failed",
                "payload": {
                    "tool_call_id": "fake-ask-expert",
                    "name": "ask_expert",
                    "index": 0,
                    "status": "failed",
                    "error_code": "ask_expert_unavailable",
                    "duration_ms": 0,
                },
            }
            return
        context = AskExpertContext(
            run_id=run_id,
            attempt_id=expert.event_attempt_id or "",
            conversation_id=conversation_id,
            workspace_id=expert.workspace_id,
            operation_id=str((expert.run_context or {}).get("operation_id") or ""),
            memory_namespace=expert.resolved_memory_namespace,
            scope_kind="workspace",
            main_agent=True,
        )
        try:
            result = await self.ask_expert_backend.invoke(
                context=context,
                workspace_expert_id=workspace_expert_id,
                task="复核方案",
            )
        except WorkbenchError as exc:
            yield {
                "type": "tool.failed",
                "payload": {
                    "tool_call_id": "fake-ask-expert",
                    "name": "ask_expert",
                    "index": 0,
                    "status": "failed",
                    "error_code": exc.code,
                    "duration_ms": 0,
                },
            }
            return
        yield {
            "type": "tool.completed",
            "payload": {
                "tool_call_id": "fake-ask-expert",
                "name": "ask_expert",
                "index": 0,
                "status": "completed",
                "duration_ms": 0,
            },
        }
        yield {"type": "text", "content": f"主 Agent 收到：{result}"}

    def cancel(self, expert, conversation_id: str) -> None:
        del expert
        self.pending.pop(conversation_id, None)

    async def delete_conversation(self, expert, conversation_id: str) -> None:
        del expert
        self.checkpoints = {key: item for key, item in self.checkpoints.items() if key[1] != conversation_id}
        self.pending.pop(conversation_id, None)

    async def reconfigure(self, expert) -> None:
        del expert

    async def invalidate_runtimes(self, runtime_ids: set[str]) -> None:
        for runtime_id in runtime_ids:
            await self.close_runtime(runtime_id)

    async def close_runtime(self, runtime_id: str) -> None:
        self.checkpoints = {key: item for key, item in self.checkpoints.items() if key[0] != runtime_id}

    async def context_usage(self, expert, conversation_id: str) -> dict | None:
        del expert, conversation_id
        return None

    async def close(self) -> None:
        self.pending.clear()
        self.checkpoints.clear()
