"""B1 Host Shell 执行器：从冻结上下文构造精确执行，不注册 Agent 工具。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from application.runs.change_set import ChangeSetLifecycle
from application.runs.execution import ExecutionBackend
from application.runs.journal import EventJournal
from application.runs.record_execution import RecordedRelease, execute_tool, started_payload
from application.sqlite_write_worker import SQLiteWriteWorker, run_sqlite_write
from domain.execution import ExecutionRequest
from domain.shell import (
    ShellApprovalError,
    ShellToolContext,
    ShellToolRequest,
    shell_action_hash,
)
from domain.side_effect import SideEffectError
from domain.toolchain import ToolchainGrant, ToolchainUnavailable


class HostShellError(RuntimeError):
    """Host Shell 准入失败；不启动 bwrap。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


BackendFactory = Callable[[ToolchainGrant], ExecutionBackend]


class HostShellExecutor:
    """一次 Shell 调用的 Host 侧编排；批准与执行是独立步骤。"""

    def __init__(
        self,
        store,
        backend_factory: BackendFactory,
        journal: EventJournal,
        change_sets: ChangeSetLifecycle | None = None,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        self.store = store
        self.backend_factory = backend_factory
        self.journal = journal
        self.change_sets = change_sets
        self.write_worker = write_worker

    def _validate_context(self, context: ShellToolContext) -> None:
        try:
            self.store.validate_shell_context(context)
        except ShellApprovalError as exc:
            raise HostShellError(exc.code, str(exc)) from exc

    def context_for_run(self, run_id: str, tool_call_id: str) -> ShellToolContext:
        return self.store.shell_context_for_approval(run_id, tool_call_id)

    async def request_approval_for_agent(self, request: ShellToolRequest, context: ShellToolContext) -> str:
        """在同一写单元内复核或创建审批，提交后只向 Agent 返回中断所需的 ID。"""
        return await run_sqlite_write(self.write_worker, lambda: self.request_approval(request, context)["approval_id"])

    def request_approval(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        now: datetime | None = None,
    ) -> dict:
        if not request.requires_approval:
            raise HostShellError("shell_approval_not_required", "standing sandbox 命令不需要审批")
        existing = self.store.shell_approval(context.run_id, context.tool_call_id)
        if existing is not None:
            stored_expiry = datetime.fromisoformat(existing["expires_at"])
            expected_hash = shell_action_hash(request.approval_payload(context, expires_at=stored_expiry))
            if expected_hash != existing["action_hash"]:
                raise HostShellError("shell_approval_context_changed", "同 tool_call 的审批请求已变化")
            if existing["status"] in ("pending", "claimed"):
                return existing
            if existing["status"] == "consumed":
                raise HostShellError("shell_approval_consumed", "审批已消费，不能重放")
            raise HostShellError("shell_approval_unavailable", "审批已取消或过期")
        return self.store.create_shell_approval(request, context, now=now)

    def approve(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
    ) -> dict:
        """用户批准只领取审批，不执行命令。"""
        if not request.requires_approval:
            raise HostShellError("shell_approval_not_required", "standing sandbox 命令不需要审批")
        self._validate_context(context)
        try:
            return self.store.claim_shell_approval(
                request,
                context,
                expected_action_hash=expected_action_hash,
            )
        except ShellApprovalError as exc:
            raise HostShellError(exc.code, str(exc)) from exc

    def reject(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
    ) -> dict:
        """用户拒绝绑定同一精确请求；pending 和 claimed 都不可再执行。"""
        if not request.requires_approval:
            raise HostShellError("shell_approval_not_required", "standing sandbox 命令不需要审批")
        self._validate_context(context)
        try:
            return self.store.reject_shell_approval(
                request,
                context,
                expected_action_hash=expected_action_hash,
            )
        except ShellApprovalError as exc:
            raise HostShellError(exc.code, str(exc)) from exc

    def build_execution_request(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        execution_id: str | None = None,
    ) -> ExecutionRequest:
        self._validate_context(context)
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
        expected_action_hash: str | None = None,
        include_preview: bool = False,
    ) -> dict:
        """standing 直接执行；升级命令只接受已 claim 的审批。

        授权消费、放行账本与 tool.started 占位在同一短事务提交；提交成功后才
        允许真实 spawn，任一步失败都不启动 bwrap。
        """
        self._validate_context(context)
        execution = self.build_execution_request(request, context)
        if request.requires_approval:
            approval = self.store.shell_approval(context.run_id, context.tool_call_id)
            if approval is None or approval["status"] != "claimed":
                raise HostShellError("shell_approval_not_claimed", "升级命令必须先由用户批准")

        grant = context.snapshot.toolchain
        if grant is None:
            raise HostShellError("toolchain_unavailable", "冻结 Snapshot 缺少 ToolchainGrant")
        try:
            grant.verify_integrity()
        except ToolchainUnavailable as exc:
            raise HostShellError("toolchain_unavailable", "冻结 ToolchainGrant 已变化") from exc
        expected = context.snapshot.toolchain_manifest_hash
        backend = self.backend_factory(grant)
        try:
            actual = getattr(backend, "toolchain_manifest_hash", None)
            if actual != expected:
                raise HostShellError("toolchain_mismatch", "backend 与冻结 ToolchainGrant 不一致")
            if self.change_sets is not None:
                try:
                    await self.change_sets.ensure_baseline(execution)
                except Exception as exc:
                    raise HostShellError("change_set_start_failed", "无法建立 ChangeSet 基线") from exc
            try:
                await self.journal.emit(
                    self.store.get_run(context.run_id),
                    "tool.started",
                    started_payload(execution),
                    attempt_id=context.attempt_id,
                    extra_append=lambda session: self.store.release_shell_side_effect(
                        session,
                        execution,
                        request,
                        context,
                        expected_action_hash=expected_action_hash,
                    ),
                )
            except (ShellApprovalError, SideEffectError) as exc:
                if self.change_sets is not None:
                    await self.change_sets.discard_baseline(execution)
                raise HostShellError(exc.code, str(exc)) from exc
            if self.change_sets is not None:
                await self.change_sets.mark_execution_started(execution)
            return await execute_tool(
                execution,
                backend=backend,
                journal=self.journal,
                include_preview=include_preview,
                release=RecordedRelease(
                    finish=lambda summary: self.store.side_effect_finisher(execution, summary),
                ),
            )
        finally:
            await backend.close()

    async def execute_for_agent(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
    ) -> dict:
        return await self.execute(
            request,
            context,
            expected_action_hash=expected_action_hash,
            include_preview=True,
        )
