"""B1 Host Shell 执行器：从冻结上下文构造精确执行，不注册 Agent 工具。"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Literal
from uuid import uuid4

from application.runs.execution import ExecutionBackend
from application.runs.journal import EventJournal
from application.runs.record_execution import execute_tool
from domain.execution import ExecutionRequest
from domain.shell import ShellApprovalError, ShellToolContext, ShellToolRequest


class HostShellError(RuntimeError):
    """Host Shell 准入失败；不启动 bwrap。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class HostShellExecutor:
    """一次 Shell 调用的 Host 侧编排；审批决策由调用方显式传入。"""

    def __init__(self, store, backend: ExecutionBackend, journal: EventJournal):
        self.store = store
        self.backend = backend
        self.journal = journal

    def request_approval(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        now: datetime | None = None,
    ) -> dict:
        if not request.requires_approval:
            raise HostShellError("shell_approval_not_required", "standing sandbox 命令不需要审批")
        return self.store.create_shell_approval(request, context, now=now)

    def build_execution_request(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        execution_id: str | None = None,
    ) -> ExecutionRequest:
        run = self.store.get_run(context.run_id)
        policy = request.effective_policy(context)
        scope = replace(context.scope, policy=policy)
        return ExecutionRequest(
            execution_id=execution_id or uuid4().hex,
            execution_snapshot_id=context.snapshot.execution_snapshot_id,
            scope=scope,
            command=request.command,
            cwd=request.workdir,
            env={},
            operation_id=run.operation_id,
            run_id=context.run_id,
            attempt_id=context.attempt_id,
            tool_call_id=context.tool_call_id,
            timeout_seconds=request.timeout_ms / 1000,
        )

    async def execute(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        approval_decision: Literal["approve", "reject"] | None = None,
    ) -> dict:
        execution = self.build_execution_request(request, context)
        if request.requires_approval:
            approval = self.store.shell_approval(context.run_id, context.tool_call_id)
            if approval is None:
                raise HostShellError("shell_approval_required", "升级命令必须先申请审批")
            if approval["status"] == "pending":
                if approval_decision == "reject":
                    self.store.cancel_shell_approval(context.run_id, context.tool_call_id)
                    raise HostShellError("shell_approval_rejected", "用户拒绝升级审批")
                if approval_decision != "approve":
                    raise HostShellError("shell_approval_required", "升级命令需要用户批准")
                try:
                    self.store.claim_shell_approval(request, context)
                except ShellApprovalError as exc:
                    raise HostShellError(exc.code, str(exc)) from exc
            elif approval["status"] != "claimed":
                raise HostShellError("shell_approval_unavailable", "审批不可用于本次 spawn")
            elif approval_decision == "reject":
                raise HostShellError("shell_approval_rejected", "用户拒绝升级审批")
            # spawn 前最后一步；失败时不启动 bwrap。
            try:
                self.store.consume_shell_approval_for_spawn(request, context)
            except ShellApprovalError as exc:
                raise HostShellError(exc.code, str(exc)) from exc
        return await execute_tool(execution, backend=self.backend, journal=self.journal)
