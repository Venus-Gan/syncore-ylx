from __future__ import annotations

import json
from collections.abc import AsyncIterator

from application.runs.api_ports import (
    RunAdmission,
    RunControl,
    RunEventStream,
    RunReader,
    RunTraceReader,
)
from application.views import RunAdmissionResult, RunTraceView, RunView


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

    def __init__(self, admission: RunAdmission, control: RunControl):
        self.admission = admission
        self.control = control

    async def create(self, conversation_id: str, operation_id: str, message: str) -> RunAdmissionResult:
        result = await self.admission.admit(conversation_id, operation_id, message)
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
        await self.control.approve(
            run_id,
            decision,
            answer=answer,
            expected_action_hash=expected_action_hash,
            expected_interrupt_id=expected_interrupt_id,
        )
