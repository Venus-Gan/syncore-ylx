from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from application.runs.api_ports import (
    RunAdmission,
    RunControl,
    RunEventStream,
    RunReader,
    RunTraceReader,
    ShellApprovalDecisions,
)
from application.sqlite_write_worker import wait_for_settled
from application.views import RunAdmissionResult, RunTraceView, RunView
from errors import ValidationError


class RunQueries:
    """Run 读取、trace 与事件流查询。"""

    def __init__(self, runs: RunReader, events: RunEventStream, traces: RunTraceReader):
        self.runs = runs
        self.event_source = events
        self.traces = traces

    def get(self, run_id: str) -> RunView:
        return self.runs.get(run_id)

    def events(self, run_id: str, after: int) -> AsyncIterator[dict]:
        return self.event_source.events(run_id, after)

    def trace(self, run_id: str) -> RunTraceView:
        return self.traces.trace(run_id)


class RunCommands:
    """Run 准入、执行启动、取消与审批恢复。"""

    def __init__(
        self,
        admission: RunAdmission,
        control: RunControl,
        shell_decisions: ShellApprovalDecisions | None = None,
    ):
        self.admission = admission
        self.control = control
        self.shell_decisions = shell_decisions

    async def create(self, conversation_id: str, operation_id: str, message: str) -> RunAdmissionResult:
        admission = asyncio.create_task(self.admission.admit(conversation_id, operation_id, message))
        try:
            result = await asyncio.shield(admission)
        except asyncio.CancelledError:
            # 准入写事务一旦提交，调用方取消不能把已创建 Run 留在 pending；
            # 等受屏蔽的准入任务落定后仍补本次 start，再传播取消。
            await wait_for_settled(admission)
            if not admission.cancelled():
                try:
                    result = admission.result()
                except Exception:
                    pass
                else:
                    if not result.idempotent_replay:
                        self.admission.start(result.run.id, message)
            raise
        if not result.idempotent_replay:
            self.admission.start(result.run.id, message)
        return result

    async def action(self, conversation_id: str, operation_id: str, action: dict) -> RunAdmissionResult:
        message = "请处理这个 A2UI action：" + json.dumps(action, ensure_ascii=False)
        return await self.create(conversation_id, operation_id, message)

    async def cancel(self, run_id: str) -> None:
        await self.control.cancel(run_id)

    async def retry(self, run_id: str) -> None:
        await self.control.retry(run_id)

    async def settle_unknown(
        self,
        run_id: str,
        *,
        actor: str,
        result: str,
        note: str | None,
    ) -> None:
        await self.control.settle_unknown(run_id, actor=actor, result=result, note=note)

    async def approve(
        self,
        run_id: str,
        decision: str,
        *,
        answer: str | None,
        expected_action_hash: str | None,
        expected_interrupt_id: str | None,
    ) -> None:
        shell = self.shell_decisions.pending(run_id) if self.shell_decisions is not None else None
        if shell is not None:
            if decision not in ("approve", "reject"):
                raise ValidationError("shell_approval_decision_invalid", "Shell 审批只支持 approve/reject")
            if not expected_action_hash:
                raise ValidationError("shell_approval_hash_required", "Shell 审批必须携带 expected_action_hash")
            await self.shell_decisions.decide(run_id, shell["tool_call_id"], decision, expected_action_hash)
            # Shell 决策已绑定并 claim/cancel；通用 Approval 只负责恢复运行。
            await self.control.approve(
                run_id,
                decision,
                answer=None,
                expected_action_hash=None,
                expected_interrupt_id=None,
            )
            return
        await self.control.approve(
            run_id,
            decision,
            answer=answer,
            expected_action_hash=expected_action_hash,
            expected_interrupt_id=expected_interrupt_id,
        )
