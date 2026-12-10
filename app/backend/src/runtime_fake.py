from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from a2ui_projector import table_message
from approval_actions import resume_decision_value
from config import Settings
from runtime_request import RuntimeRequest, config_hash, runtime_memory_namespace


def _fake_request(expert) -> RuntimeRequest:
    if isinstance(expert, RuntimeRequest):
        return expert
    workspace = str(Path(expert.workspace).resolve())
    agent_home = str(Path(expert.agent_home).resolve())
    runtime_id = str(expert.id)
    memory_namespace = str(getattr(expert, "memory_namespace", "") or runtime_memory_namespace(runtime_id))
    digest = config_hash(
        {
            "runtime_id": runtime_id,
            "workspace_id": getattr(expert, "workspace_id", runtime_id),
            "scope_kind": str(getattr(expert, "scope_kind", "workspace")),
            "scope_id": str(getattr(expert, "scope_id", runtime_id)),
            "workspace": workspace,
            "agent_home": agent_home,
            "prompt": getattr(expert, "prompt", ""),
            "reasoning_level": getattr(expert, "reasoning_level", None),
            "memory_namespace": memory_namespace,
        }
    )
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
        self.ask_expert_backend = None

    def bind_ask_expert_backend(self, backend) -> None:
        self.ask_expert_backend = backend

    async def prepare_request(self, expert) -> RuntimeRequest:
        return _fake_request(expert)

    def request_from_run(self, run, expert) -> RuntimeRequest:
        base = _fake_request(expert)
        return RuntimeRequest.from_run(run, expert, base.system_prompt)

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        a2ui_enabled = (
            expert.a2ui_enabled if isinstance(expert, RuntimeRequest) else bool(getattr(expert, "a2ui_enabled", True))
        )
        if resume_decision:
            self.pending.pop(conversation_id, None)
            if resume_decision_value(resume_decision)["decision"] == "approve":
                workspace = Path(expert.workspace_dir if isinstance(expert, RuntimeRequest) else expert.workspace)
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
        if "模拟 Provider 401" in prompt:
            raise RuntimeError("Error code: 401 - Invalid API key")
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

    def cancel(self, expert, conversation_id: str) -> None:
        del expert
        self.pending.pop(conversation_id, None)

    async def delete_conversation(self, expert, conversation_id: str) -> None:
        del expert
        self.pending.pop(conversation_id, None)

    async def reconfigure(self, expert) -> None:
        del expert

    async def invalidate_runtimes(self, runtime_ids: set[str]) -> None:
        del runtime_ids

    async def close_runtime(self, runtime_id: str) -> None:
        del runtime_id

    async def context_usage(self, expert, conversation_id: str) -> dict | None:
        del expert, conversation_id
        return None

    async def close(self) -> None:
        self.pending.clear()
