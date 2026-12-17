from __future__ import annotations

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
from application.sqlite_write_worker import continue_after_settled_write
from application.views import RunAdmissionResult, RunTraceView, RunView
from domain.conversation_inputs import ConversationInputCommand, RunControlCommand
from domain.side_effect import SideEffectSettlement
from errors import ConflictError, ValidationError


class RunQueries:
    """Run 读取、trace 与事件流查询。"""

    def __init__(self, runs: RunReader, events: RunEventStream, traces: RunTraceReader):
        self.runs = runs
        self.event_source = events
        self.traces = traces

    def input_log_ids(self, conversation_id: str, input_id: str) -> dict[str, str]:
        return self.runs.input_log_ids(conversation_id, input_id)

    def side_effect_log_ids(self, run_id: str, effect_id: str | None) -> dict[str, str]:
        return self.runs.side_effect_log_ids(run_id, effect_id)

    def side_effects(self, run_id: str) -> list[dict]:
        return self.runs.side_effects(run_id)

    def control_target(self, run_id: str, attempt_id: str | None) -> tuple[RunView, str]:
        run = self.get(run_id)
        if attempt_id is None:
            if len(run.attempts) != 1 or run.attempts[0].attempt_no != 1:
                raise ConflictError("control_target_conflict", "请指定操作时看到的 Attempt")
            attempt_id = run.attempts[0].id
        return run, attempt_id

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
        def start(result: RunAdmissionResult) -> None:
            if not result.idempotent_replay:
                self.admission.start(result.run.id, message)

        # 不再遮蔽整段准入：等锁/等模型请求时取消应直接退出；只有写事务
        # 已经落定成功时，worker 的落定信号才驱动补 start 并继续传播取消。
        return await continue_after_settled_write(self.admission.admit(conversation_id, operation_id, message), start)

    async def action(self, conversation_id: str, operation_id: str, action: dict) -> RunAdmissionResult:
        message = "请处理这个 A2UI action：" + json.dumps(action, ensure_ascii=False)
        return await self.create(conversation_id, operation_id, message)

    async def submit_input(self, conversation_id: str, command: ConversationInputCommand) -> dict:
        return await self.control.submit_input(conversation_id, command)

    async def confirm_input(self, conversation_id: str, input_id: str) -> dict:
        return await self.control.confirm_input(conversation_id, input_id)

    def input_capabilities(self, conversation_id: str) -> dict:
        return self.control.input_capabilities(conversation_id)

    def inputs(self, conversation_id: str) -> list[dict]:
        return self.control.inputs(conversation_id)

    async def apply_control(self, command: RunControlCommand) -> dict:
        return await self.control.apply_control(command)

    async def interrupt(self, run_id: str, attempt_id: str) -> None:
        await self.control.interrupt(run_id, attempt_id)

    async def cancel(self, run_id: str, attempt_id: str | None = None) -> None:
        await self.control.cancel(run_id, attempt_id)

    async def resume(self, run_id: str, attempt_id: str | None) -> None:
        await self.control.resume(run_id, attempt_id)

    async def retry(self, run_id: str, attempt_id: str | None = None) -> None:
        await self.control.retry(run_id, attempt_id)

    async def settle_side_effect(self, run_id: str, effect_id: str, settlement: SideEffectSettlement) -> dict:
        return await self.control.settle_side_effect(run_id, effect_id, settlement)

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
            if expected_interrupt_id is not None and expected_interrupt_id != shell["approval_id"]:
                raise ConflictError("approval_target_mismatch", "审批中断与当前请求不一致")

            async def resume_after_shell_decision(_: dict) -> None:
                # Shell 决策已绑定并 claim/cancel；通用 Approval 只负责恢复运行。
                await self.control.approve(
                    run_id,
                    decision,
                    answer=None,
                    expected_action_hash=None,
                    expected_interrupt_id=shell["approval_id"],
                )

            await continue_after_settled_write(
                self.shell_decisions.decide(run_id, shell["tool_call_id"], decision, expected_action_hash),
                resume_after_shell_decision,
            )
            return
        await self.control.approve(
            run_id,
            decision,
            answer=answer,
            expected_action_hash=expected_action_hash,
            expected_interrupt_id=expected_interrupt_id,
        )
