from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import replace

from pydantic import TypeAdapter

from application.runs.admission import RunAdmission
from application.runs.ask_expert import AskExpertService
from application.runs.journal import (
    DURABLE_EXCLUSIONS,
    SUBSCRIBER_CLOSED,
    TERMINAL_EVENT_TYPES,
    EventJournal,
)
from application.runs.loop import ExecutionLoop, safe_error
from application.runs.ports import RuntimeAdapter, ToolchainGrantResolver
from application.sqlite_write_worker import (
    SQLiteWriteSettledCancelled,
    SQLiteWriteWorker,
    await_settled_task,
    continue_after_settled_write,
    run_sqlite_write,
)
from approval_actions import normalize_hitl_event
from domain.conversation_inputs import ConversationInputCommand, RunControlCommand
from domain.execution import TERMINAL_STATUSES
from domain.run_attempts import ResumeDecision
from domain.side_effect import SideEffectSettlement
from errors import WorkbenchError
from schemas import ConversationSnapshot
from store import WorkbenchStore

__all__ = [
    "DURABLE_EXCLUSIONS",
    "SUBSCRIBER_CLOSED",
    "TERMINAL_EVENT_TYPES",
    "RunCoordinator",
    "safe_error",
]

logger = logging.getLogger("syncore.workbench.coordinator")


class RunCoordinator:
    """Run 应用的稳定 facade。

    准入、执行以及 durable/live 事件分别由 RunAdmission、ExecutionLoop 和
    EventJournal 所有；本类只保留调用方长期使用的兼容方法与可观察属性。
    """

    def __init__(
        self,
        store: WorkbenchStore,
        runtime: RuntimeAdapter,
        buffer_size: int = 2048,
        heartbeat_seconds: float = 15.0,
        cancel_timeout_seconds: float = 1.0,
        ask_expert_timeout_seconds: float = 300.0,
        toolchain_resolver: ToolchainGrantResolver | None = None,
        sqlite_write_worker: SQLiteWriteWorker | None = None,
    ):
        self.store = store
        self.runtime = runtime
        self.sqlite_write_worker = sqlite_write_worker
        self.change_sets = None
        self.admission = RunAdmission(store, runtime, toolchain_resolver, write_worker=sqlite_write_worker)
        self.journal = EventJournal(
            store,
            buffer_size=buffer_size,
            heartbeat_seconds=heartbeat_seconds,
            snapshot_provider=self.public_snapshot,
            write_worker=sqlite_write_worker,
        )
        self.ask_expert = AskExpertService(
            store,
            runtime,
            self.journal.emit,
            timeout_seconds=ask_expert_timeout_seconds,
            locks=self.admission,
            write_worker=sqlite_write_worker,
        )
        binder = getattr(runtime, "bind_ask_expert_backend", None)
        if callable(binder):
            binder(self.ask_expert)
        self.loop = ExecutionLoop(
            store,
            runtime,
            self.journal,
            normalize_hitl_event=normalize_hitl_event,
            cancel_timeout_seconds=cancel_timeout_seconds,
            ask_expert=self.ask_expert,
            write_worker=sqlite_write_worker,
            admission=self.admission,
        )

    def attach_change_sets(self, manager) -> None:
        """由 composition 注入 Run 级 ChangeSet 管理器；loop 不导入 adapter。"""
        self.change_sets = manager
        self.loop.change_sets = manager

    async def recover_interrupted_change_sets(self) -> None:
        """启动中断后，在接收新 Attempt 前补齐 Shell ChangeSet 的 baseline_lost。"""
        if self.change_sets is None:
            return
        for run, attempt_id in self.store.interrupted_change_set_attempts():
            try:
                await self.change_sets.finalize_run(run, attempt_id, "interrupted")
            except Exception:
                logger.exception(
                    "interrupted ChangeSet recovery failed",
                    extra={"event": "change_set.recovery_failed", "context": {"run_id": run.id}},
                )
                try:
                    await self.journal.emit(
                        run,
                        "change_set.finalize_failed",
                        {
                            "status": "failed",
                            "reason": "change_set_finalize_failed",
                            "error_code": "change_set_startup_recovery_failed",
                            "limitation": "finalize_failed",
                        },
                        attempt_id=attempt_id,
                        allow_historical_attempt=True,
                    )
                except Exception:
                    logger.exception(
                        "interrupted ChangeSet fallback event failed",
                        extra={"event": "change_set.event_failed"},
                    )

    # 以下属性只暴露既有测试/调用方使用的观察面，写入方仍是唯一所有者。
    @property
    def buffer_size(self) -> int:
        return self.journal.buffer_size

    @property
    def heartbeat_seconds(self) -> float:
        return self.journal.heartbeat_seconds

    @property
    def cancel_timeout_seconds(self) -> float:
        return self.loop.cancel_timeout_seconds

    @property
    def tasks(self) -> dict:
        return self.loop.tasks

    @property
    def buffers(self) -> dict:
        return self.journal.buffers

    @property
    def subscribers(self) -> dict:
        return self.journal.subscribers

    @property
    def drafts(self) -> dict:
        return self.loop.drafts

    @property
    def pending_tool_calls(self) -> dict:
        return self.loop.pending_tool_calls

    @property
    def runtime_locks(self) -> dict:
        return self.admission.runtime_locks

    @property
    def closing(self) -> bool:
        return self.loop.closing

    def locked_runtimes(self, runtime_ids):
        """按 ID 排序获取多个运行身份临界区，避免配置变更与 Run 准入交错。"""
        return self.admission.locked_runtimes(runtime_ids)

    def locked_conversations(self, conversation_ids):
        """组合草稿更新与 Run 准入共用会话临界区。"""
        return self.admission.locked_conversations(conversation_ids)

    async def admit_run(self, conversation_id: str, operation_id: str, message: str) -> tuple:
        """在同一运行身份锁内生成配置快照并持久化 Run。"""
        return await self.admission.admit_run(conversation_id, operation_id, message)

    def start_run(self, run_id: str, message: str | None, resume_decision: ResumeDecision | None = None) -> None:
        self.loop.start_run(run_id, message, resume_decision)

    async def interrupt(self, run_id: str, attempt_id: str) -> None:
        await self.loop.interrupt(run_id, attempt_id)

    async def cancel(self, run_id: str, attempt_id: str | None = None) -> None:
        await self.loop.cancel(run_id, attempt_id)

    async def apply_control(self, command: RunControlCommand) -> dict:
        if command.kind == "retry":
            return await self.retry(command.target_run_id, command.target_attempt_id, command=command)
        return await self.loop.stop_control(command)

    async def submit_input(self, conversation_id: str, command: ConversationInputCommand) -> dict:
        async with self.admission.locked_conversations({conversation_id}):
            return await run_sqlite_write(
                self.sqlite_write_worker,
                lambda: self.store.submit_input(conversation_id, command),
            )

    async def confirm_input(self, conversation_id: str, input_id: str) -> dict:
        def start(promoted):
            if promoted is not None:
                run, message = promoted
                self.start_run(run.id, message)

        try:
            promoted = await continue_after_settled_write(
                self.admission.confirm_input(conversation_id, input_id), start
            )
        except WorkbenchError:
            raise
        except Exception as exc:
            # 数据库错误可能带有输入正文。保留回执，允许按同一 ID 重试。
            logger.error(
                "queued input confirmation failed",
                extra={
                    "event": "queue.promotion_failed",
                    "conversation_id": conversation_id,
                    "context": {"error_type": type(exc).__name__},
                },
            )
            raise WorkbenchError("queue_promotion_failed", "队首投递失败，请稍后重试", 503) from None
        receipt = self.store.input_receipt(conversation_id, input_id)
        return {**receipt, "idempotent_replay": promoted is None}

    def input_capabilities(self, conversation_id: str) -> dict:
        return self.store.input_capabilities(conversation_id)

    def inputs(self, conversation_id: str) -> list[dict]:
        return self.store.inputs_for_conversation(conversation_id)

    async def resume(self, run_id: str, attempt_id: str | None = None) -> None:
        await self.loop.wait_for_settlement(run_id)
        async with self.journal.serialize_publication(run_id):
            await continue_after_settled_write(
                self.admission.resume_run(run_id, attempt_id), self.journal.publish_approval
            )

    async def retry(
        self, run_id: str, attempt_id: str | None = None, *, command: RunControlCommand | None = None
    ) -> dict | None:
        await self.loop.wait_for_settlement(run_id)
        previous = self.loop.tasks.get(run_id)
        if previous is not None and not previous.done() and self.store.get_run(run_id).status in TERMINAL_STATUSES:
            # 旧 Attempt 的终态提交已可见但清理可能还没退出；先等旧任务收尾，
            # 否则新 Attempt 已落库，start_run 会因旧任务仍在 tasks 中拒绝启动。
            try:
                await await_settled_task(previous)
            except asyncio.CancelledError:
                current_task = asyncio.current_task()
                caller_cancelled = current_task is not None and current_task.cancelling() > 0
                if not previous.cancelled() or caller_cancelled:
                    raise
            except Exception:
                pass

        async def start(result: tuple) -> None:
            run, message = result[:2]
            if message is None:
                return
            # 初检时 Run 可能仍是活动态（终态提交尚未可见）；准入写事务会在
            # 前一 Attempt 提交后成功创建新 Attempt。旧 loop task 的清理尚未
            # 退出时不能直接 start_run，必须等它释放 tasks 占位。
            previous_task = self.loop.tasks.get(run.id)
            if previous_task is not None and not previous_task.done():
                try:
                    await await_settled_task(previous_task)
                except asyncio.CancelledError:
                    self.loop.start_run(run.id, message)
                    raise
                except Exception:
                    pass
            self.loop.start_run(run.id, message)

        if command is not None:
            retry = self.admission.retry_run(run_id, attempt_id, command=command)
            _, _, receipt = await continue_after_settled_write(retry, start)
            return receipt
        retry = self.admission.retry_run(run_id, attempt_id) if attempt_id else self.admission.retry_run(run_id)
        await continue_after_settled_write(retry, start)
        return None

    async def settle_side_effect(self, run_id: str, effect_id: str, settlement: SideEffectSettlement) -> dict:
        return await run_sqlite_write(
            self.sqlite_write_worker,
            lambda: self.store.settle_side_effect(effect_id, run_id=run_id, settlement=settlement),
        )

    async def settle_unknown(
        self,
        run_id: str,
        *,
        actor: str,
        result: str,
        note: str | None,
    ) -> None:
        await run_sqlite_write(
            self.sqlite_write_worker,
            lambda: self.store.settle_unknown_side_effects(
                run_id,
                actor=actor,
                result=result,
                note=note,
            ),
        )

    async def approve(
        self,
        run_id: str,
        decision: str,
        *,
        answer: str | None = None,
        expected_action_hash: str | None = None,
        expected_interrupt_id: str | None = None,
    ) -> None:
        run = self.store.get_run(run_id)
        try:
            approval_id = await run_sqlite_write(
                self.sqlite_write_worker,
                lambda: self.store.claim_approval(
                    run_id,
                    decision,
                    answer=answer,
                    expected_action_hash=expected_action_hash,
                    expected_interrupt_id=expected_interrupt_id,
                ),
            )
        except SQLiteWriteSettledCancelled as exc:
            approval_id = exc.result
            await self._finish_claimed_approval(run, run_id, approval_id, decision, answer)
            raise
        await self._finish_claimed_approval(run, run_id, approval_id, decision, answer)

    async def _finish_claimed_approval(
        self, run, run_id: str, approval_id: str, decision: str, answer: str | None
    ) -> None:
        """审批领取一经提交必须完成恢复；调用方再次取消也不能跳过。"""
        task = asyncio.create_task(self._complete_claimed_approval(run, run_id, approval_id, decision, answer))
        await await_settled_task(task)

    async def _complete_claimed_approval(
        self, run, run_id: str, approval_id: str, decision: str, answer: str | None
    ) -> None:
        resume = await run_sqlite_write(
            self.sqlite_write_worker, lambda: self.store.claimed_resume(run_id, approval_id)
        )
        resume = replace(resume, answer=answer)
        logger.info(
            "run approval decided",
            extra={
                "event": "run.approval_decided",
                "attempt_id": resume.attempt_id,
                "run_id": run.id,
                "conversation_id": run.conversation_id,
                "operation_id": run.operation_id,
                "context": {"decision": decision, "approval_id": approval_id},
            },
        )
        previous = self.loop.tasks.get(run_id)
        if previous and not previous.done():
            await previous
        if (
            self.store.get_run(run_id).status != "waiting_for_approval"
            or self.store.current_attempt_id(run_id) != resume.attempt_id
        ):
            raise WorkbenchError("approval_not_pending", "审批已停止或目标 Attempt 已变化")
        self.loop.start_run(run_id, None, resume)

    def apply_snapshot(self, snapshot: dict) -> dict:
        run_id = snapshot.get("active_run_id")
        snapshot["draft"] = self.loop.drafts.get(run_id, "") if run_id else ""
        snapshot["approval"] = (
            (self.store.pending_shell_approval_payload(run_id) or self.store.pending_approval_payload(run_id))
            if run_id
            else None
        )
        return snapshot

    def public_snapshot(self, conversation_id: str) -> dict:
        raw = self.apply_snapshot(self.store.snapshot(conversation_id))
        return TypeAdapter(ConversationSnapshot).validate_python(raw).model_dump(mode="json")

    async def emit(self, run, event_type: str, payload: dict) -> dict:
        return await self.journal.emit(run, event_type, payload)

    def events(self, run_id: str, after: int) -> AsyncIterator[dict]:
        # 直接返回 journal 生成器，保证调用方 aclose 时执行订阅清理。
        return self.journal.events(run_id, after)

    async def close(self) -> None:
        try:
            await self.loop.close()
        finally:
            if self.change_sets is not None:
                await self.change_sets.close()
            if getattr(self, "sqlite_write_worker", None) is not None:
                await self.sqlite_write_worker.close()
