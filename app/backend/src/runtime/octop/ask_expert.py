"""Octop 兼容的受控 ask_expert 工具。

工具只从 LangGraph 注入的 ToolRuntime.configurable 读取 Host 上下文；模型参数
只有已登记 WorkspaceExpert ID 与任务文本，不能传入 scope、policy、memory 或审批
策略。真正校验与 Invocation 由 application/runs/ask_expert.py 所有。
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import ToolException, tool
from pydantic import BaseModel, Field

from application.runs.ports import AskExpertBackend, AskExpertContext
from errors import WorkbenchError

ASK_EXPERT_TOOL_NAME = "ask_expert"


class AskExpertArgs(BaseModel):
    """主 Agent 可见的完整参数面；不存在任何权限字段。"""

    workspace_expert_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="当前 Workspace 中已登记的 WorkspaceExpert ID。",
    )
    task: str = Field(
        ...,
        min_length=1,
        max_length=8000,
        description="交给专家执行的单一、完整任务；专家结果会返回当前主 Run。",
    )


def cast_context(raw: dict[str, Any]) -> dict[str, Any]:
    """把 RunnableConfig 中的原始字典收敛为 AskExpertContext 的构造参数。"""

    return {
        "run_id": str(raw.get("run_id") or ""),
        "attempt_id": str(raw.get("attempt_id") or ""),
        "conversation_id": str(raw.get("conversation_id") or ""),
        "workspace_id": str(raw.get("workspace_id") or ""),
        "operation_id": str(raw.get("operation_id") or ""),
        "memory_namespace": str(raw.get("memory_namespace") or ""),
        "scope_kind": str(raw.get("scope_kind") or ""),
        "main_agent": bool(raw.get("main_agent")),
    }


def build_ask_expert_tool(backend: AskExpertBackend | None):
    """构造仅绑定受控 backend 的工具实例；backend 未就绪时不挂载。"""

    @tool(ASK_EXPERT_TOOL_NAME, args_schema=AskExpertArgs)
    async def ask_expert(
        workspace_expert_id: str,
        task: str,
        runtime: ToolRuntime,
    ) -> str:
        """调用当前 Workspace 已登记的专家，并把结果返回当前主 Agent。

        仅 Workspace 主 Agent 可用。专家使用自己的 runtime Home 与 Workspace
        共享记忆；不会创建侧栏会话、不能继续派生，也不能跨 Workspace 或提升权限。
        """

        configurable = runtime.config.get("configurable") if isinstance(runtime.config, dict) else None
        raw = configurable.get("host_ask_expert") if isinstance(configurable, dict) else None
        if not isinstance(raw, dict) or backend is None:
            raise ToolException("ask_expert_not_allowed: 只允许 Workspace 主 Agent 调用 ask_expert")
        try:
            context = AskExpertContext(**cast_context(raw))
        except (TypeError, ValueError) as exc:
            raise ToolException("ask_expert_not_allowed: ask_expert 上下文不完整") from exc
        try:
            return await backend.invoke(
                context=context,
                workspace_expert_id=workspace_expert_id,
                task=task,
            )
        except WorkbenchError as exc:
            raise ToolException(f"{exc.code}: {exc.message}") from exc
        except Exception as exc:
            raise ToolException(f"ask_expert_failed: {exc.__class__.__name__}") from exc

    return ask_expert
