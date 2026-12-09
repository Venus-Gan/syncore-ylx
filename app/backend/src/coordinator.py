from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pydantic import TypeAdapter

from application.runs.ports import RuntimeAdapter
from approval_actions import normalize_hitl_event
from domain.execution import ACTIVE_STATUSES, TERMINAL_STATUSES
from errors import ConflictError
from logging_setup import log_context
from profile_view import effective_profile
from schemas import ConversationSnapshot
from store import WorkbenchError, WorkbenchStore

DURABLE_EXCLUSIONS = {"message.delta", "message.reasoning"}
TERMINAL_EVENT_TYPES = {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}
SUBSCRIBER_CLOSED = object()
logger = logging.getLogger("syncore.workbench.coordinator")


def safe_error(exc: Exception) -> str:
    message = re.sub(r"sk-[A-Za-z0-9_-]+", "[redacted]", str(exc))
    message = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[redacted]", message)
    message = re.sub(
        r"(?i)((?:api[_-]?key|authorization|x-api-key|token|secret)\s*[:=]\s*)[^\s,;]+",
        r"\1[redacted]",
        message,
    )
    return message[:500]


class RunCoordinator:
    def __init__(
        self,
        store: WorkbenchStore,
        runtime: RuntimeAdapter,
        buffer_size: int = 2048,
        heartbeat_seconds: float = 15.0,
        cancel_timeout_seconds: float = 1.0,
    ):
        self.store = store
        self.runtime = runtime
        self.buffer_size = buffer_size
        self.heartbeat_seconds = heartbeat_seconds
        self.cancel_timeout_seconds = cancel_timeout_seconds
        self.tasks: dict[str, asyncio.Task] = {}
        self.buffers: dict[str, deque[dict]] = defaultdict(lambda: deque(maxlen=self.buffer_size))
        self.subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self.drafts: dict[str, str] = defaultdict(str)
        self.pending_tool_calls: dict[str, set[str]] = defaultdict(set)
        self.profile_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.closing = False

    @asynccontextmanager
    async def locked_profiles(self, profile_ids):
        """按 ID 排序获取多个 Profile 临界区，避免配置变更与 Run 准入交错。"""
        ordered = [self.profile_locks[profile_id] for profile_id in sorted(set(profile_ids))]
        for lock in ordered:
            await lock.acquire()
        try:
            yield
        finally:
            for lock in reversed(ordered):
                lock.release()

    async def admit_run(self, conversation_id: str, operation_id: str, message: str) -> tuple:
        """在同一 Profile 锁内生成配置快照并持久化 Run。"""
        conversation = self.store.get_conversation(conversation_id)
        profile = effective_profile(self.store.get_profile(conversation.profile_id), conversation)
        async with self.locked_profiles({profile.id}):
            current = self.store.get_conversation(conversation_id)
            if current.archived_at is not None:
                raise ConflictError("conversation_archived", "会话已归档，请先恢复后再运行")
            workspace = self.store.get_workspace(current.profile.workspace_id)
            if workspace.archived_at is not None:
                raise ConflictError("workspace_archived", "所属工作区已归档，请先恢复")
            if self.store.find_run_by_operation(conversation_id, operation_id) is not None:
                return self.store.create_run(conversation_id, operation_id, message)
            runtime_request = await self.runtime.prepare_request(profile)
            return self.store.create_run(
                conversation_id,
                operation_id,
                message,
                runtime_request=runtime_request,
            )

    def start_run(self, run_id: str, message: str, resume_decision: str | None = None) -> None:
        if run_id in self.tasks and not self.tasks[run_id].done():
            raise WorkbenchError("run_already_active", "Run 已在执行")
        task = asyncio.create_task(self._execute(run_id, message, resume_decision))
        self.tasks[run_id] = task

    async def _execute(self, run_id: str, message: str | None, resume_decision: str | None) -> None:
        run = self.store.get_run(run_id)
        profile = self.store.get_profile(run.runtime_id)
        runtime_request = self.runtime.request_from_run(run, profile)
        with log_context(
            run_id=run.id,
            conversation_id=run.conversation_id,
            operation_id=run.operation_id,
        ):
            await self._execute_run(run, runtime_request, message, resume_decision)

    async def _execute_run(self, run, runtime_request, message: str | None, resume_decision: str | None) -> None:
        initial = resume_decision is None
        started = time.perf_counter()
        first_delta_logged = False
        logger.info(
            "run starting",
            extra={"event": "run.started", "context": {"resume": not initial}},
        )
        try:
            try:
                self.store.transition(run.id, ("pending", "waiting_for_approval"), "running")
            except WorkbenchError as exc:
                if exc.code != "run_status_conflict":
                    raise
                current = self.store.get_run(run.id)
                if current.status == "cancelling":
                    await self._settle_cancel(run, "cancel_before_execution")
                return
            if initial:
                await self.emit(run, "run.started", {"status": "running"})
            async for event in self.runtime.stream(
                runtime_request, run.conversation_id, run.id, message, resume_decision
            ):
                event_type = event.get("type")
                if event_type == "reasoning":
                    text = str(event.get("content", ""))
                    if not text:
                        continue
                    if not first_delta_logged:
                        first_delta_logged = True
                        logger.info(
                            "first streamed reasoning chunk",
                            extra={
                                "event": "run.first_delta",
                                "duration_ms": (time.perf_counter() - started) * 1000,
                                "context": {"kind": "reasoning"},
                            },
                        )
                    await self.emit(run, "message.reasoning", {"text": text})
                elif event_type == "text":
                    text = str(event.get("content", ""))
                    if not text:
                        continue
                    if not first_delta_logged:
                        first_delta_logged = True
                        logger.info(
                            "first streamed text chunk",
                            extra={
                                "event": "run.first_delta",
                                "duration_ms": (time.perf_counter() - started) * 1000,
                                "context": {"kind": "text"},
                            },
                        )
                    self.drafts[run.id] += text
                    await self.emit(run, "message.delta", {"text": text})
                elif event_type == "a2ui":
                    for payload in event.get("messages", []):
                        surface = payload.get("createSurface", {}).get("surfaceId", run.id)
                        saved = self.store.save_a2ui(run, surface, payload)
                        await self.emit(
                            run,
                            "a2ui.message",
                            {"id": saved.id, "surface_id": surface, "message": payload},
                        )
                elif event_type == "a2ui_error":
                    await self.emit(run, "a2ui.error", {"message": str(event.get("message", "A2UI 解析失败"))})
                elif event_type == "hitl_required":
                    try:
                        approval = self.store.create_pending_approval(run, event)
                    except WorkbenchError as exc:
                        if exc.code != "approval_already_exists":
                            raise
                        existing = self.store.approval_for_interrupt(run.id, str(event.get("approval_id") or ""))
                        if existing is None or existing.status not in ("responding", "resolved"):
                            raise
                        replayed = normalize_hitl_event(event)["action_payload"]
                        replayed_hash = self.store.approval_action_hash(
                            run.id,
                            existing.interrupt_id,
                            replayed,
                            existing.config_hash,
                            existing.runtime_revision,
                        )
                        if replayed_hash != existing.action_hash:
                            raise
                        # 某些 LangGraph 恢复流会先重放已解决的旧 interrupt；Host 幂等忽略。
                        logger.info(
                            "duplicate hitl event ignored",
                            extra={
                                "event": "run.approval_duplicate_ignored",
                                "context": {"approval_id": existing.interrupt_id},
                            },
                        )
                        continue
                    logger.info(
                        "run waiting for approval",
                        extra={"event": "run.approval_required", "context": {"approval_id": approval["approval_id"]}},
                    )
                    await self.emit(run, "approval.required", approval)
                    return
                elif event_type == "artifact":
                    saved = self.store.save_artifact(
                        run,
                        runtime_request.runtime_id,
                        event["name"],
                        event["relative_path"],
                        event["content_type"],
                        event["size"],
                        root_kind=str(event.get("root_kind") or "workspace"),
                        content_hash=event.get("content_hash"),
                    )
                    await self.emit(
                        run,
                        "artifact.available",
                        {
                            "id": saved.id,
                            "name": saved.name,
                            "root_kind": saved.root_kind,
                            "relative_path": saved.relative_path,
                            "content_type": saved.content_type,
                            "size": saved.size,
                            "content_hash": saved.content_hash,
                        },
                    )
                elif event_type == "usage":
                    payload = event.get("payload") or {}
                    self.store.record_usage(run.id, payload, call_id=payload.get("call_id"))
                elif event_type and event_type.startswith("tool."):
                    payload = event.get("payload", {})
                    call_id = str(payload.get("tool_call_id") or "")
                    if call_id:
                        if event_type == "tool.started":
                            self.pending_tool_calls[run.id].add(call_id)
                        elif event_type in ("tool.completed", "tool.failed"):
                            self.pending_tool_calls[run.id].discard(call_id)
                    await self.emit(run, event_type, payload)
            current = self.store.get_run(run.id)
            if current.status == "cancelling":
                await self._settle_cancel(run, "cancel_race")
                return
            if self.pending_tool_calls.get(run.id):
                # 工具已接受但没有结果：不能伪装为成功，也不得自动重放非幂等副作用。
                await self._settle_terminal(
                    run,
                    "interrupted",
                    "工具已接受但结果未知，运行标为 interrupted",
                    {"status": "interrupted", "reason": "unknown_tool_result"},
                )
                return
            if self.drafts.get(run.id):
                saved = self.store.complete_message(run, self.drafts[run.id])
                await self.emit(run, "message.completed", {"id": saved.id, "content": saved.content})
            self.drafts.pop(run.id, None)
            await self._settle_terminal(run, "succeeded", None, {"status": "succeeded"})
            if self.store.get_run(run.id).status == "succeeded":
                self.store.resolve_approval(run.id, success=True)
                logger.info("run completed", extra={"event": "run.completed"})
        except asyncio.CancelledError:
            target = "interrupted" if self.closing or self.pending_tool_calls.get(run.id) else "cancelled"
            await self._settle_cancel(run, "host_closing" if self.closing else "cancel_requested", target)
        except Exception as exc:
            message = safe_error(exc)
            current = self.store.get_run(run.id)
            if current.status == "cancelling":
                await self._settle_cancel(run, "cancel_race")
            else:
                await self._settle_terminal(run, "failed", message, {"status": "failed", "message": message})
            logger.error(
                "run failed",
                extra={"event": "run.failed", "error_code": "RUN_FAILED", "context": {"error": message}},
            )
        finally:
            self.tasks.pop(run.id, None)
            self.pending_tool_calls.pop(run.id, None)

    async def _settle_terminal(self, run, target: str, error: str | None, payload: dict) -> bool:
        try:
            self.store.transition(run.id, ACTIVE_STATUSES, target, error)
        except WorkbenchError as exc:
            if exc.code != "run_status_conflict":
                raise
            logger.warning(
                "terminal transition rejected",
                extra={"event": "run.transition_rejected", "context": {"run_id": run.id, "target": target}},
            )
            return False
        if target != "succeeded":
            self.store.cancel_pending_approvals(run.id)
            self.store.resolve_approval(run.id, success=False)
        await self.emit(run, "run." + ("completed" if target == "succeeded" else target), payload)
        return True

    async def _settle_cancel(self, run, reason: str, target: str | None = None) -> bool:
        resolved = target or ("interrupted" if self.pending_tool_calls.get(run.id) else "cancelled")
        error = "工具已接受但结果未知，不能确认副作用是否完成" if resolved == "interrupted" else None
        payload = {"status": resolved, "reason": reason}
        if resolved == "interrupted":
            payload["unknown_side_effects"] = True
        try:
            self.store.transition(run.id, ACTIVE_STATUSES, resolved, error)
        except WorkbenchError as exc:
            if exc.code != "run_status_conflict":
                raise
            current = self.store.get_run(run.id)
            if current.status in TERMINAL_STATUSES:
                return False
            raise
        self.store.cancel_pending_approvals(run.id)
        self.store.resolve_approval(run.id, success=False)
        self.drafts.pop(run.id, None)
        logger.info("run %s", resolved, extra={"event": "run." + resolved, "context": {"reason": reason}})
        await self.emit(run, "run." + resolved, payload)
        return True

    async def emit(self, run, event_type: str, payload: dict) -> dict:
        durable = event_type not in DURABLE_EXCLUSIONS
        seq, conversation_id, operation_id = self.store.append_event(
            run.id,
            event_type,
            payload,
            durable=durable,
        )
        event = {
            "version": "1",
            "run_id": run.id,
            "conversation_id": conversation_id,
            "operation_id": operation_id,
            "seq": seq,
            "type": event_type,
            "payload": payload,
        }
        # 持久事件已提交后再进入 buffer/广播；delta 只进入有界 buffer。
        self.buffers[run.id].append(event)
        for queue in list(self.subscribers[run.id]):
            if not self._offer(queue, event):
                self._disconnect_subscriber(run.id, queue)
        return event

    @staticmethod
    def _offer(queue: asyncio.Queue, event: dict) -> bool:
        try:
            queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            return False

    def _disconnect_subscriber(self, run_id: str, queue: asyncio.Queue) -> None:
        """只断开该慢订阅者，不把 QueueFull 暴露给 Run 执行。"""
        self.subscribers[run_id].discard(queue)
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(SUBSCRIBER_CLOSED)
        logger.warning(
            "slow SSE subscriber disconnected",
            extra={"event": "sse.subscriber_disconnected", "context": {"run_id": run_id}},
        )

    async def cancel(self, run_id: str) -> None:
        run = self.store.get_run(run_id)
        if run.status in TERMINAL_STATUSES:
            return
        if run.status != "cancelling":
            try:
                self.store.transition(run_id, ACTIVE_STATUSES, "cancelling")
            except WorkbenchError as exc:
                if exc.code != "run_status_conflict":
                    raise
                run = self.store.get_run(run_id)
                if run.status in TERMINAL_STATUSES:
                    return
        self.store.cancel_pending_approvals(run_id)
        logger.info(
            "run cancellation requested",
            extra={
                "event": "run.cancel_requested",
                "run_id": run_id,
                "conversation_id": run.conversation_id,
                "operation_id": run.operation_id,
            },
        )
        conversation = self.store.get_conversation(run.conversation_id)
        profile = effective_profile(self.store.get_profile(conversation.profile_id), conversation)
        try:
            self.runtime.cancel(profile, run.conversation_id)
        except Exception:
            logger.exception("runtime cancel failed", extra={"event": "run.cancel_runtime_failed"})
        task = self.tasks.get(run_id)
        if task and not task.done():
            # 先等 Runtime 协作停止；超过有界窗口才取消 Host task 兜底。
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=self.cancel_timeout_seconds)
            except TimeoutError:
                logger.warning(
                    "runtime cancel exceeded grace; cancelling host task",
                    extra={"event": "run.cancel_timeout", "run_id": run_id},
                )
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        current = self.store.get_run(run_id)
        if current.status in ACTIVE_STATUSES:
            await self._settle_cancel(run, "cancel_without_executor")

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
        approval_id = self.store.claim_approval(
            run_id,
            decision,
            answer=answer,
            expected_action_hash=expected_action_hash,
            expected_interrupt_id=expected_interrupt_id,
        )
        resume = self.store.claimed_resume(run_id)
        resume["answer"] = answer
        logger.info(
            "run approval decided",
            extra={
                "event": "run.approval_decided",
                "run_id": run.id,
                "conversation_id": run.conversation_id,
                "operation_id": run.operation_id,
                "context": {"decision": decision, "approval_id": approval_id},
            },
        )
        previous = self.tasks.get(run_id)
        if previous and not previous.done():
            await previous
        self.start_run(run_id, None, resume)

    def apply_snapshot(self, snapshot: dict) -> dict:
        run_id = snapshot.get("active_run_id")
        snapshot["draft"] = self.drafts.get(run_id, "") if run_id else ""
        snapshot["approval"] = self.store.pending_approval_payload(run_id) if run_id else None
        return snapshot

    def public_snapshot(self, conversation_id: str) -> dict:
        raw = self.apply_snapshot(self.store.snapshot(conversation_id))
        return TypeAdapter(ConversationSnapshot).validate_python(raw).model_dump(mode="json")

    @staticmethod
    def _event_dto(event) -> dict:
        return {
            "version": "1",
            "run_id": event.run_id,
            "conversation_id": event.conversation_id,
            "operation_id": event.operation_id,
            "seq": event.seq,
            "type": event.type,
            "payload": event.payload,
        }

    def _reset_event(self, run, latest_seq: int, reason: str) -> dict:
        return {
            "version": "1",
            "run_id": run.id,
            "conversation_id": run.conversation_id,
            "operation_id": run.operation_id,
            "seq": latest_seq,
            "type": "run.reset",
            "payload": {
                "reason": reason,
                "latest_seq": latest_seq,
                "snapshot": self.public_snapshot(run.conversation_id),
            },
        }

    async def events(self, run_id: str, after: int) -> AsyncIterator[dict]:
        """durable、buffer 与 live 共用一个游标；缺口用 run.reset 重新对齐。"""
        self.store.get_run(run_id)
        queue: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.subscribers[run_id].add(queue)
        cursor = after
        try:
            while True:
                run = self.store.get_run(run_id)
                available: dict[int, dict] = {}
                for event in self.store.durable_events(run_id, cursor):
                    if event.seq > cursor:
                        available[event.seq] = self._event_dto(event)
                for event in self.buffers[run_id]:
                    if event["seq"] > cursor:
                        available[event["seq"]] = event
                next_seq = min(available) if available else None
                latest_seq = run.seq

                if latest_seq > cursor and (next_seq is None or next_seq > cursor + 1):
                    reset = self._reset_event(run, latest_seq, "delta_gap")
                    cursor = latest_seq
                    yield reset
                    continue

                if next_seq is not None:
                    event = available[next_seq]
                    cursor = next_seq
                    yield event
                    if event["type"] in TERMINAL_EVENT_TYPES:
                        return
                    continue

                if run.status in TERMINAL_STATUSES:
                    return

                try:
                    event = await asyncio.wait_for(queue.get(), timeout=self.heartbeat_seconds)
                except TimeoutError:
                    yield {"type": "heartbeat"}
                    continue
                if event is SUBSCRIBER_CLOSED:
                    return
        finally:
            self.subscribers[run_id].discard(queue)

    async def close(self) -> None:
        self.closing = True
        run_ids = list(self.tasks)
        tasks = list(self.tasks.values())
        for run_id in run_ids:
            try:
                run = self.store.get_run(run_id)
                conversation = self.store.get_conversation(run.conversation_id)
                profile = effective_profile(self.store.get_profile(conversation.profile_id), conversation)
                self.runtime.cancel(profile, run.conversation_id)
            except Exception:
                logger.exception("runtime cancel failed during close", extra={"event": "run.cancel_runtime_failed"})
        for task in tasks:
            task.cancel()
        if tasks:
            _done, pending = await asyncio.wait(tasks, timeout=self.cancel_timeout_seconds)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=1.0)
        # Host 关闭与显式取消共用同一结算语义；未响应取消的任务也留下明确终态。
        for run_id in run_ids:
            try:
                run = self.store.get_run(run_id)
            except WorkbenchError:
                continue
            if run.status in ACTIVE_STATUSES:
                await self._settle_cancel(run, "host_closing", "interrupted")
        await self.runtime.close()
