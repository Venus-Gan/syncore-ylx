"""Octop 兼容的最小 Shell 工具：模型参数只进入 ShellToolRequest 校验。"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any, Protocol

from langchain.tools import ToolRuntime
from langchain_core.tools import ToolException, tool
from langgraph.errors import GraphBubbleUp
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from domain.shell import ShellApprovalError, ShellToolContext, ShellToolRequest

SHELL_TOOL_NAME = "shell"


class ShellBackend(Protocol):
    def context_for_run(self, run_id: str, tool_call_id: str) -> ShellToolContext: ...
    async def request_approval_for_agent(self, request: ShellToolRequest, context: ShellToolContext) -> str: ...
    async def execute_for_agent(self, request: ShellToolRequest, context: ShellToolContext) -> dict: ...


class ShellArgs(BaseModel):
    """模型可见参数；不存在 approval、decision、hash、env、roots 或 policy。"""

    command: str = Field(..., min_length=1, max_length=65536)
    description: str = Field(..., min_length=1, max_length=500)
    workdir: str = Field(default=".", max_length=4096)
    timeout_ms: int | None = Field(default=None, ge=1, le=300000)
    sandbox_permissions: str | None = Field(default=None, max_length=64)
    justification: str | None = Field(default=None, max_length=2000)


def _arguments(args: ShellArgs) -> dict[str, Any]:
    return {name: value for name, value in args.model_dump().items() if value is not None}


def _safe_preview(value: object, context: ShellToolContext) -> str:
    # 占位符也算模型预览字节，脱敏不能扩大已分配的单流或双流总预算。
    def mask(source: str, label: str) -> str:
        return label if len(label) <= len(source.encode()) else "*"

    text = str(value or "")
    for root, label in ((context.scope.working_root, "<workspace>"), (context.scope.runtime_home, "<runtime>")):
        text = text.replace(root.as_posix(), mask(root.as_posix(), label))
    text = re.sub(r"sk-[A-Za-z0-9_-]{4,}", lambda m: mask(m[0], "[redacted]"), text)
    text = re.sub(r"(?i)(bearer\s+)([A-Za-z0-9._~+/=-]+)", lambda m: m[1] + mask(m[2], "[redacted]"), text)
    return text


def _failed(summary: dict) -> bool:
    return (
        summary.get("exit_code") != 0
        or bool(summary.get("error"))
        or bool(summary.get("timed_out"))
        or bool(summary.get("cancelled"))
        or bool(summary.get("unknown_side_effects"))
        or bool(summary.get("output_limit_reached"))
        or bool(summary.get("spool_errors"))
    )


def _public_result(summary: dict, context: ShellToolContext) -> str:
    return json.dumps(
        {
            "exit_code": summary.get("exit_code"),
            "timed_out": bool(summary.get("timed_out")),
            "cancelled": bool(summary.get("cancelled")),
            "unknown_side_effects": bool(summary.get("unknown_side_effects")),
            "output_limit_reached": bool(summary.get("output_limit_reached")),
            "output_truncated": bool(summary.get("output_truncated")),
            "sandbox": summary.get("sandbox"),
            "stdout_preview": _safe_preview(summary.get("stdout_preview"), context),
            "stderr_preview": _safe_preview(summary.get("stderr_preview"), context),
            "artifact_ids": list(summary.get("artifact_ids") or []),
            "error": summary.get("error"),
            "spool_errors": list(summary.get("spool_errors") or []),
        },
        ensure_ascii=False,
    )


def _hitl_request(args: ShellArgs, approval_id: str) -> dict[str, Any]:
    return {
        "id": approval_id,
        "action_requests": [
            {
                "name": SHELL_TOOL_NAME,
                "args": _arguments(args),
                "description": "Shell 升级命令需要用户审批。",
            }
        ],
        "review_configs": [{"action_name": SHELL_TOOL_NAME, "allowed_decisions": ["approve", "reject"]}],
    }


async def run_shell_arguments(
    backend: ShellBackend,
    arguments: dict[str, Any],
    context: ShellToolContext,
    *,
    interrupt_fn=interrupt,
) -> str:
    try:
        request = ShellToolRequest.from_model_arguments(arguments, context)
        if not request.requires_approval:
            summary = await backend.execute_for_agent(request, context)
            payload = _public_result(summary, context)
            if _failed(summary):
                raise ToolException(payload)
            return payload

        # 等待审批写入时调用方可能复用参数字典，展示内容须与已校验的请求一致。
        review_args = ShellArgs(**arguments)
        approval_id = await backend.request_approval_for_agent(request, context)
        response = interrupt_fn(_hitl_request(review_args, approval_id))
        decisions = response.get("decisions") if isinstance(response, dict) else None
        decision = decisions[0] if isinstance(decisions, list) and decisions else None
        if not isinstance(decision, dict) or decision.get("type") != "approve":
            raise ToolException("shell_approval_rejected: 用户未批准 Shell 命令")
        summary = await backend.execute_for_agent(request, context)
        payload = _public_result(summary, context)
        if _failed(summary):
            raise ToolException(payload)
        return payload
    except (ToolException, GraphBubbleUp):
        raise
    except Exception as exc:
        code = getattr(exc, "code", None) or "shell_failed"
        if isinstance(exc, ShellApprovalError):
            code = exc.code
        raise ToolException(str(code)) from exc


def build_shell_tool(backend: ShellBackend | None):
    @tool(SHELL_TOOL_NAME, args_schema=ShellArgs)
    async def shell(
        command: str,
        description: str,
        workdir: str = ".",
        timeout_ms: int | None = None,
        sandbox_permissions: str | None = None,
        justification: str | None = None,
        runtime: ToolRuntime = None,
    ) -> str:
        """在冻结 Workspace 沙箱中执行命令；升级权限需要真实用户审批。"""

        configurable = runtime.config.get("configurable") if isinstance(runtime.config, dict) else None
        raw = configurable.get("host_shell") if isinstance(configurable, dict) else None
        if backend is None or not isinstance(raw, dict):
            raise ToolException("shell_not_allowed: Shell 工具未启用")
        run_id = str(raw.get("run_id") or "")
        tool_call_id = str(getattr(runtime, "tool_call_id", None) or "")
        if not run_id or not tool_call_id:
            raise ToolException("shell_context_missing: Shell 工具上下文不完整")
        context = backend.context_for_run(run_id, tool_call_id)
        if raw.get("attempt_id") != context.attempt_id:
            raise ToolException("shell_context_invalid: Shell 已不属于当前 Attempt")
        invocation_id = raw.get("invocation_id")
        # 旧主图配置只提供会话身份。Host 会按 Run 校验，显式子调用不能继承主线程。
        main_thread_id = raw.get("main_thread_id", None if invocation_id else raw.get("conversation_id"))
        context = replace(context, invocation_id=invocation_id, main_thread_id=main_thread_id)
        args = ShellArgs(
            command=command,
            description=description,
            workdir=workdir,
            timeout_ms=timeout_ms,
            sandbox_permissions=sandbox_permissions,
            justification=justification,
        )
        return await run_shell_arguments(backend, _arguments(args), context)

    # 默认 ToolNode 会重新抛出 ToolException。将已脱敏的失败预览作为 error
    # ToolMessage 回送模型，保留 Host 的 tool.failed 事实与审批中断语义。
    shell.handle_tool_error = True
    return shell
