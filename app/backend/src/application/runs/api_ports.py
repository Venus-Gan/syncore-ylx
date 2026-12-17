"""Run HTTP 用例拥有的窄 ports；由 coordinator/store 的外层 facade 实现。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from application.views import RunAdmissionResult, RunTraceView, RunView
from domain.conversation_inputs import ConversationInputCommand, RunControlCommand
from domain.side_effect import SideEffectSettlement


class RunAdmission(Protocol):
    async def admit(self, conversation_id: str, operation_id: str, message: str) -> RunAdmissionResult: ...

    def start(self, run_id: str, message: str) -> None: ...


class RunControl(Protocol):
    async def submit_input(self, conversation_id: str, command: ConversationInputCommand) -> dict: ...

    async def confirm_input(self, conversation_id: str, input_id: str) -> dict: ...

    def input_capabilities(self, conversation_id: str) -> dict: ...

    def inputs(self, conversation_id: str) -> list[dict]: ...

    async def apply_control(self, command: RunControlCommand) -> dict: ...

    async def interrupt(self, run_id: str, attempt_id: str) -> None: ...

    async def cancel(self, run_id: str, attempt_id: str | None = None) -> None: ...

    async def resume(self, run_id: str, attempt_id: str | None) -> None: ...

    async def retry(self, run_id: str, attempt_id: str | None = None) -> None: ...

    async def settle_side_effect(self, run_id: str, effect_id: str, settlement: SideEffectSettlement) -> dict: ...

    async def settle_unknown(
        self,
        run_id: str,
        *,
        actor: str,
        result: str,
        note: str | None,
    ) -> None: ...

    async def approve(
        self,
        run_id: str,
        decision: str,
        *,
        answer: str | None,
        expected_action_hash: str | None,
        expected_interrupt_id: str | None,
    ) -> None: ...


class ShellApprovalDecisions(Protocol):
    """Shell 审批的人类决策 port；由 composition adapter 实现。"""

    def pending(self, run_id: str) -> dict | None: ...

    async def decide(
        self,
        run_id: str,
        tool_call_id: str,
        decision: str,
        expected_action_hash: str,
    ) -> dict: ...


class RunReader(Protocol):
    def input_log_ids(self, conversation_id: str, input_id: str) -> dict[str, str]: ...

    def side_effect_log_ids(self, run_id: str, effect_id: str | None) -> dict[str, str]: ...

    def side_effects(self, run_id: str) -> list[dict]: ...

    def get(self, run_id: str) -> RunView: ...


class RunEventStream(Protocol):
    def events(self, run_id: str, after: int) -> AsyncIterator[dict]: ...


class RunTraceReader(Protocol):
    def trace(self, run_id: str) -> RunTraceView: ...
