from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Protocol

from a2ui_projector import A2UIStreamProjector, part_payload, table_message
from config import Settings
from db_models import AgentProfileRecord


class RuntimeAdapter(Protocol):
    async def stream(
        self,
        profile: AgentProfileRecord,
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: str | None,
    ) -> AsyncIterator[dict[str, Any]]: ...

    def cancel(self, conversation_id: str) -> None: ...

    async def reconfigure(self, profile: AgentProfileRecord) -> None: ...

    async def close(self) -> None: ...


class FakeRuntime:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.pending: dict[str, str] = {}

    async def stream(self, profile, conversation_id, run_id, message, resume_decision):
        if resume_decision:
            self.pending.pop(conversation_id, None)
            if resume_decision == "approve":
                artifact = Path(profile.agent_home) / "artifacts" / f"run-{run_id[:8]}.md"
                artifact.parent.mkdir(parents=True, exist_ok=True)
                artifact.write_text(
                    "# Run 审批产物\n\n本次文件写入已在隔离 workspace 中获批。\n",
                    encoding="utf-8",
                )
                yield {"type": "text", "content": "审批已通过，文件已写入隔离工作区。"}
                yield {
                    "type": "artifact",
                    "name": artifact.name,
                    "relative_path": str(artifact.relative_to(Path(profile.agent_home))),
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

    def cancel(self, conversation_id: str) -> None:
        self.pending.pop(conversation_id, None)

    async def reconfigure(self, profile: AgentProfileRecord) -> None:
        self.pending.clear()

    async def close(self) -> None:
        self.pending.clear()


class OctopRuntime:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.manager = None
        self.agent_id: str | None = None
        self.projector = A2UIStreamProjector()
        self.a2ui_streams: dict[str, object] = {}

    async def _ensure_agent(self, profile: AgentProfileRecord) -> str:
        if self.agent_id:
            return self.agent_id
        if not self.settings.openai_api_key:
            raise RuntimeError("未配置 OPENAI_API_KEY，无法启动真实模型")
        from octop_harness import HarnessAgentConfig as Config
        from octop_harness import HarnessAgentManager, ModelConfig, ProviderConfig

        workspace = await asyncio.to_thread(lambda: Path(profile.workspace).resolve())
        agent_home = await asyncio.to_thread(lambda: Path(profile.agent_home).resolve())
        await asyncio.to_thread(workspace.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(agent_home.mkdir, parents=True, exist_ok=True)
        model = self.settings.openai_model
        config = Config(
            workspace_dir=agent_home,
            name=profile.name,
            system_prompt=profile.prompt + "\n" + self.projector.prompt_snippet,
            backend={"type": "filesystem", "root_dir": str(workspace), "virtual_mode": True},
            providers=[
                ProviderConfig(
                    id="openai-compatible",
                    name="OpenAI-compatible",
                    base_url=self.settings.openai_base_url,
                    api_key=self.settings.openai_api_key,
                    models=[ModelConfig(id=model, input=["text"])],
                )
            ],
            default_model=f"openai-compatible/{model}",
        )
        self.manager = HarnessAgentManager()
        entry = await self.manager.acreate_agent(config)
        self.agent_id = entry.agent_id
        return self.agent_id

    async def stream(self, profile, conversation_id, run_id, message, resume_decision):
        agent_id = await self._ensure_agent(profile)
        if self.manager is None:
            raise RuntimeError("runtime 尚未初始化")
        from octop_harness import ChatRequest

        if resume_decision:
            decisions = [{"type": "approve" if resume_decision == "approve" else "reject"}]
            chunks = self.manager.resume_hitl(agent_id, conversation_id, decisions)
        else:
            chunks = self.manager.stream(
                agent_id,
                ChatRequest(messages=message or "", thread_id=conversation_id, user="local-user"),
            )
        processor = self.projector.generator.create_processor(
            {"1.0": {"supportedCatalogIds": self.projector.catalog_ids}}
        )
        a2ui_stream = self.a2ui_streams.get(conversation_id)
        if a2ui_stream is None:
            a2ui_stream = processor.open_stream(after_rejected_block="continue")
            self.a2ui_streams[conversation_id] = a2ui_stream
        async for chunk in chunks:
            if not isinstance(chunk, dict):
                content = getattr(chunk, "content", None)
                if content:
                    yield {"type": "text", "content": str(content)}
                continue
            chunk_type = chunk.get("type")
            if chunk_type == "token":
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
                payload = chunk.get("payload") if isinstance(chunk.get("payload"), dict) else chunk
                yield {
                    "type": "hitl_required",
                    "approval_id": str(payload.get("id") or payload.get("interrupt_id") or run_id),
                    "title": "Agent 请求工具审批",
                    "description": "请审查工具操作后决定是否继续。",
                    "action": str(payload.get("action") or "tool_call"),
                    "raw": payload,
                }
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
        self.a2ui_streams.pop(conversation_id, None)

    def cancel(self, conversation_id: str) -> None:
        if self.manager and self.agent_id:
            self.manager.cancel(self.agent_id, conversation_id)

    async def reconfigure(self, profile: AgentProfileRecord) -> None:
        await self.close()

    async def close(self) -> None:
        if self.manager:
            await self.manager.aclose()
            self.manager = None
            self.agent_id = None
            self.a2ui_streams.clear()


def create_runtime(settings: Settings) -> RuntimeAdapter:
    if settings.runtime == "fake":
        return FakeRuntime(settings)
    if settings.runtime == "octop":
        return OctopRuntime(settings)
    raise ValueError(f"未知 SYNCore_RUNTIME: {settings.runtime}")
