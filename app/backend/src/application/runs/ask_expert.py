from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol

from application.ports import RuntimeLocks
from application.runs.ports import AskExpertContext, RuntimeAdapter
from application.sqlite_write_worker import (
    SQLiteWriteSettledCancelled,
    SQLiteWriteWorker,
    await_settled_task,
    run_sqlite_write,
)
from domain.execution import ACTIVE_STATUSES
from domain.ownership import WorkspaceExpertExecution
from errors import ConflictError, NotFoundError, ValidationError, WorkbenchError
from logging_setup import log_context
from runtime_request import RuntimeRequest

logger = logging.getLogger("syncore.workbench.ask_expert")

MAX_TASK_CHARS = 8000
_USAGE_KEYS = (
    "input_tokens",
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
    "total_tokens",
)


class AskExpertStore(Protocol):
    """ask_expert 所需的最小持久化能力；由 Store facade 注入。"""

    def get_run(self, run_id: str) -> Any: ...

    def current_attempt_id(self, run_id: str) -> str | None: ...

    def workspace_expert_execution(self, workspace_expert_id: str) -> WorkspaceExpertExecution | None: ...

    def has_active_execution_for_workspace_expert(self, workspace_expert_id: str) -> bool: ...

    def create_invocation(self, **kwargs: Any) -> Any: ...

    def update_invocation(self, invocation_id: str, **kwargs: Any) -> Any: ...

    def invocations_for_run(self, run_id: str) -> list[Any]: ...


class EventEmitter(Protocol):
    def __call__(
        self, run: Any, event_type: str, payload: dict, *, attempt_id: str | None = None
    ) -> Awaitable[dict]: ...


@dataclass(frozen=True)
class _InvocationStart:
    run: Any
    invocation: Any
    payload: dict
    thread_id: str


@dataclass(frozen=True, slots=True)
class _RunSnapshot:
    id: str
    conversation_id: str
    operation_id: str


@dataclass(frozen=True, slots=True)
class _InvocationSnapshot:
    id: str
    parent_invocation_id: str | None
    workspace_expert_id: str | None


@dataclass
class _ChildState:
    text: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    pending_tools: set[str] = field(default_factory=set)
    hitl_required: bool = False


def _safe_error(exc: Exception) -> str:
    message = re.sub(r"sk-[A-Za-z0-9_-]+", "[redacted]", str(exc))
    message = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[redacted]", message)
    message = re.sub(
        r"(?i)((?:api[_-]?key|authorization|x-api-key|token|secret)\s*[:=]\s*)[^\s,;]+",
        r"\1[redacted]",
        message,
    )
    return (message or exc.__class__.__name__)[:500]


def _merge_usage(target: dict[str, int], incoming: dict[str, Any]) -> None:
    for key in _USAGE_KEYS:
        value = incoming.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            continue
        target[key] = target.get(key, 0) + value
    target["calls"] = target.get("calls", 0) + 1


class AskExpertService:
    """受控 WorkspaceExpert 子调用：校验、Invocation 生命周期与子执行。

    本服务不创建 Conversation，不写私有长期 memory，也不接受模型提供的 scope、
    policy 或记忆参数；所有跨作用域字段均来自父 Run 的持久化 Attempt。
    """

    def __init__(
        self,
        store: AskExpertStore,
        runtime: RuntimeAdapter,
        emit: EventEmitter,
        *,
        locks: RuntimeLocks,
        timeout_seconds: float = 300.0,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        if timeout_seconds <= 0:
            raise ValueError("ask_expert timeout_seconds 必须大于 0")
        self.store = store
        self.runtime = runtime
        self.emit = emit
        self.timeout_seconds = timeout_seconds
        self.locks = locks
        self.write_worker = write_worker
        self._call_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def invoke(
        self,
        *,
        context: AskExpertContext,
        workspace_expert_id: str,
        task: str,
    ) -> str:
        self._validate_context(context)
        if not isinstance(workspace_expert_id, str) or not workspace_expert_id.strip():
            raise NotFoundError("workspace_expert_not_found", "WorkspaceExpert 不存在")
        if len(workspace_expert_id.strip()) > 64:
            raise ValidationError("ask_expert_target_invalid", "workspace_expert_id 无效")
        clean_task = task.strip() if isinstance(task, str) else ""
        if not clean_task:
            raise ValidationError("ask_expert_task_invalid", "ask_expert.task 不能为空")
        if len(clean_task) > MAX_TASK_CHARS:
            raise ValidationError(
                "ask_expert_task_invalid",
                f"ask_expert.task 不能超过 {MAX_TASK_CHARS} 字符",
            )

        target = workspace_expert_id.strip()
        preview = self.store.workspace_expert_execution(target)
        lock_ids = {target}
        if preview is not None:
            lock_ids.add(preview.expert_id)
        # 同实例子调用沿用原有串行等待语义；该调用锁只隔离子调用，不替代共享实例准入锁。
        async with self._call_lock(target):
            try:
                execution, start = await self._admit_invocation(context, target, lock_ids)
            except SQLiteWriteSettledCancelled as exc:
                # 准入写事务已经提交；取消必须结算已占用的 Invocation，不能开始子模型。
                execution, start = exc.result
                await await_settled_task(
                    asyncio.create_task(self._cancel_admitted_invocation(context, execution, start))
                )
                raise
            return await self._invoke_locked(context, execution, clean_task, start)

    def _call_lock(self, workspace_expert_id: str) -> asyncio.Lock:
        return self._call_locks[workspace_expert_id]

    async def _admit_invocation(self, context: AskExpertContext, target: str, lock_ids: set[str]):
        # 共享实例锁只覆盖短准入：核对配置并持久化活动 Invocation 后即释放，不覆盖子模型调用。
        async with self.locks.locked_runtimes(lock_ids):
            execution = self.store.workspace_expert_execution(target)
            self._validate_execution(context, execution)
            try:
                start = await run_sqlite_write(self.write_worker, lambda: self._begin_invocation(context, execution))
            except SQLiteWriteSettledCancelled as exc:
                exc.result = (execution, exc.result)
                raise
        return execution, start

    def _begin_invocation(self, context: AskExpertContext, execution: WorkspaceExpertExecution) -> _InvocationStart:
        run = self.store.get_run(context.run_id)
        if run.status not in ACTIVE_STATUSES:
            raise ConflictError("ask_expert_run_inactive", "父 Run 已结算，不能发起 ask_expert")
        if run.conversation_id != context.conversation_id:
            raise ConflictError("ask_expert_not_allowed", "ask_expert 上下文与父 Run 不一致")
        if self.store.current_attempt_id(context.run_id) != context.attempt_id:
            raise ConflictError("ask_expert_not_allowed", "ask_expert 上下文与当前 Attempt 不一致")
        if self.store.has_active_execution_for_workspace_expert(execution.workspace_expert_id):
            raise ConflictError("workspace_expert_busy", "该 WorkspaceExpert 仍有活动执行")

        thread_id = f"inv-{context.run_id}-{context.attempt_id}-{uuid.uuid4().hex}"
        invocation = self.store.create_invocation(
            run_id=context.run_id,
            attempt_id=context.attempt_id,
            invocation_thread_id=thread_id,
            parent_invocation_id=None,
            workspace_expert_id=execution.workspace_expert_id,
            status="pending",
        )
        self.store.update_invocation(
            invocation.id,
            status="running",
            started=True,
            expected_attempt_id=context.attempt_id,
        )
        return _InvocationStart(
            run=_RunSnapshot(run.id, run.conversation_id, run.operation_id),
            invocation=_InvocationSnapshot(
                invocation.id,
                invocation.parent_invocation_id,
                invocation.workspace_expert_id,
            ),
            payload=self._payload(context, invocation),
            thread_id=thread_id,
        )

    @staticmethod
    def _validate_context(context: AskExpertContext) -> None:
        if not context.main_agent or context.scope_kind != "workspace":
            raise ConflictError(
                "ask_expert_not_allowed",
                "ask_expert 只允许 Workspace 主 Agent 调用，子 Agent 不得继续派生",
            )
        if not all(
            (
                context.workspace_id,
                context.run_id,
                context.attempt_id,
                context.conversation_id,
                context.memory_namespace,
            )
        ):
            raise ConflictError("ask_expert_not_allowed", "ask_expert 缺少受控 Run 上下文")

    def _validate_execution(
        self,
        context: AskExpertContext,
        execution: WorkspaceExpertExecution | None,
    ) -> None:
        if execution is None:
            raise NotFoundError("workspace_expert_not_found", "WorkspaceExpert 不存在")
        if execution.workspace_id != context.workspace_id:
            raise ConflictError("workspace_expert_cross_workspace", "不能跨 Workspace 调用 WorkspaceExpert")
        if execution.workspace_expert_archived:
            raise ConflictError("workspace_expert_archived", "已归档的 WorkspaceExpert 不能执行")
        if execution.expert_archived:
            raise ConflictError("expert_archived", "所属 Expert 已归档")
        if execution.workspace_archived:
            raise ConflictError("workspace_archived", "所属 Workspace 已归档")
        if not execution.has_complete_config:
            raise ConflictError("workspace_expert_config_invalid", "缺少固定版本配置，请先显式同步 WorkspaceExpert")
        home = Path(execution.runtime_home)
        if not home.is_absolute() or home.is_symlink() or not home.is_dir():
            raise ConflictError("workspace_expert_runtime_missing", "WorkspaceExpert 执行目录不可用")

    async def _cancel_admitted_invocation(
        self,
        context: AskExpertContext,
        execution: WorkspaceExpertExecution,
        start: _InvocationStart,
    ) -> None:
        """准入已提交但调用方已取消：只结算 Invocation，不启动子模型。"""
        await self._finish(
            start.invocation.id, "cancelled", error="ask_expert_cancelled", attempt_id=context.attempt_id
        )
        await self.emit(
            start.run,
            "invocation.cancelled",
            {**start.payload, "error_code": "ask_expert_cancelled"},
            attempt_id=context.attempt_id,
        )
        logger.info(
            "ask_expert invocation cancelled",
            extra={
                "event": "ask_expert.cancelled",
                "run_id": context.run_id,
                "attempt_id": context.attempt_id,
                "invocation_id": start.invocation.id,
                "conversation_id": context.conversation_id,
                "workspace_expert_id": execution.workspace_expert_id,
                "context": {**start.payload, "error_code": "ask_expert_cancelled"},
            },
        )

    async def _invoke_locked(
        self,
        context: AskExpertContext,
        execution: WorkspaceExpertExecution,
        task: str,
        start: _InvocationStart,
    ) -> str:
        run = start.run
        invocation = start.invocation
        payload = start.payload
        thread_id = start.thread_id
        try:
            await self.emit(
                run, "invocation.started", {**payload, "task_chars": len(task)}, attempt_id=context.attempt_id
            )
            logger.info(
                "ask_expert invocation started",
                extra={
                    "event": "ask_expert.started",
                    "run_id": context.run_id,
                    "attempt_id": context.attempt_id,
                    "invocation_id": invocation.id,
                    "conversation_id": context.conversation_id,
                    "workspace_expert_id": execution.workspace_expert_id,
                    "context": {**payload, "task_chars": len(task)},
                },
            )

            child_request = await self._child_request(context, execution, invocation.id)
        except asyncio.CancelledError:
            await self._finish(invocation.id, "cancelled", error="ask_expert_cancelled", attempt_id=context.attempt_id)
            await self.emit(
                run,
                "invocation.cancelled",
                {**payload, "error_code": "ask_expert_cancelled"},
                attempt_id=context.attempt_id,
            )
            raise
        except Exception as exc:
            error = _safe_error(exc)
            await self._finish(invocation.id, "failed", error=error, attempt_id=context.attempt_id)
            await self.emit(
                run,
                "invocation.failed",
                {**payload, "error_code": "ask_expert_runtime_unavailable"},
                attempt_id=context.attempt_id,
            )
            logger.error(
                "ask_expert runtime unavailable",
                extra={
                    "event": "ask_expert.failed",
                    "error_code": "ASK_EXPERT_RUNTIME_UNAVAILABLE",
                    "run_id": context.run_id,
                    "attempt_id": context.attempt_id,
                    "invocation_id": invocation.id,
                    "conversation_id": context.conversation_id,
                    "workspace_expert_id": execution.workspace_expert_id,
                    "context": {**payload, "error": error},
                },
            )
            raise WorkbenchError(
                "ask_expert_runtime_unavailable",
                "WorkspaceExpert 运行时不可用",
                502,
            ) from exc

        state = _ChildState()
        started = time.perf_counter()
        try:
            with log_context(
                run_id=context.run_id,
                conversation_id=context.conversation_id,
                operation_id=context.operation_id,
                attempt_id=context.attempt_id,
                invocation_id=invocation.id,
            ):
                await asyncio.wait_for(
                    self._consume_child(
                        run=run,
                        request=child_request,
                        thread_id=thread_id,
                        task=task,
                        state=state,
                        payload=payload,
                        attempt_id=context.attempt_id,
                    ),
                    timeout=self.timeout_seconds,
                )
            if state.pending_tools:
                # 子流正常结束但仍有已接受工具没有结果：不能把缺失结果当成成功，
                # 先停止子 runtime，再走现有未知副作用异常路径结算 Invocation 与父 Run。
                self.runtime.cancel(child_request, thread_id)
                raise WorkbenchError(
                    "ask_expert_unknown_side_effects",
                    "WorkspaceExpert 工具已接受但结果未知，副作用状态不明确",
                    502,
                )
            if state.hitl_required:
                raise ConflictError(
                    "ask_expert_requires_approval",
                    "WorkspaceExpert 需要人工审批，ask_expert 不能代替父 Run 的审批通道",
                )
        except TimeoutError:
            self.runtime.cancel(child_request, thread_id)
            error_code = "ask_expert_unknown_side_effects" if state.pending_tools else "ask_expert_timeout"
            status = "interrupted" if state.pending_tools else "timed_out"
            await self._finish(
                invocation.id, status, usage=state.usage, error=error_code, attempt_id=context.attempt_id
            )
            event_type = "invocation.failed" if status == "interrupted" else "invocation.timed_out"
            await self.emit(
                run,
                event_type,
                {
                    **payload,
                    "error_code": error_code,
                    "unknown_side_effects": bool(state.pending_tools),
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                },
                attempt_id=context.attempt_id,
            )
            logger.error(
                "ask_expert timed out",
                extra={
                    "event": "ask_expert.timed_out",
                    "error_code": error_code.upper(),
                    "run_id": context.run_id,
                    "attempt_id": context.attempt_id,
                    "invocation_id": invocation.id,
                    "conversation_id": context.conversation_id,
                    "workspace_expert_id": execution.workspace_expert_id,
                    "context": {**payload, "unknown_side_effects": bool(state.pending_tools)},
                },
            )
            raise WorkbenchError(error_code, "WorkspaceExpert 调用超时，结果不完整", 504) from None
        except asyncio.CancelledError:
            self.runtime.cancel(child_request, thread_id)
            status = "interrupted" if state.pending_tools else "cancelled"
            error = "ask_expert_unknown_side_effects" if state.pending_tools else "ask_expert_cancelled"
            await self._finish(invocation.id, status, usage=state.usage, error=error, attempt_id=context.attempt_id)
            await self.emit(
                run,
                "invocation.cancelled",
                {
                    **payload,
                    "error_code": error,
                    "unknown_side_effects": bool(state.pending_tools),
                },
                attempt_id=context.attempt_id,
            )
            logger.info(
                "ask_expert invocation cancelled",
                extra={
                    "event": "ask_expert.cancelled",
                    "run_id": context.run_id,
                    "attempt_id": context.attempt_id,
                    "invocation_id": invocation.id,
                    "conversation_id": context.conversation_id,
                    "workspace_expert_id": execution.workspace_expert_id,
                    "context": {**payload, "error_code": error},
                },
            )
            raise
        except Exception as exc:
            unknown = bool(state.pending_tools)
            status = "interrupted" if unknown else "failed"
            if unknown:
                error_code = "ask_expert_unknown_side_effects"
            elif isinstance(exc, WorkbenchError):
                error_code = exc.code
            else:
                error_code = "ask_expert_failed"
            error = error_code if unknown or isinstance(exc, WorkbenchError) else _safe_error(exc)
            await self._finish(invocation.id, status, usage=state.usage, error=error, attempt_id=context.attempt_id)
            await self.emit(
                run,
                "invocation.failed",
                {
                    **payload,
                    "error_code": error_code,
                    "unknown_side_effects": unknown,
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                },
                attempt_id=context.attempt_id,
            )
            logger.error(
                "ask_expert invocation failed",
                extra={
                    "event": "ask_expert.failed",
                    "error_code": "ASK_EXPERT_UNKNOWN_SIDE_EFFECTS" if unknown else "ASK_EXPERT_FAILED",
                    "run_id": context.run_id,
                    "attempt_id": context.attempt_id,
                    "invocation_id": invocation.id,
                    "conversation_id": context.conversation_id,
                    "workspace_expert_id": execution.workspace_expert_id,
                    "context": {**payload, "error": error, "unknown_side_effects": unknown},
                },
            )
            if unknown:
                raise WorkbenchError(
                    "ask_expert_unknown_side_effects",
                    "WorkspaceExpert 工具已接受但结果未知，副作用状态不明确",
                    502,
                ) from exc
            raise WorkbenchError("ask_expert_failed", "WorkspaceExpert 调用失败", 502) from exc

        result = "".join(state.text).strip() or "专家已完成调用，但没有返回文本。"
        await self._finish(invocation.id, "succeeded", usage=state.usage, attempt_id=context.attempt_id)
        await self.emit(
            run,
            "invocation.completed",
            {
                **payload,
                "result_chars": len(result),
                "duration_ms": int((time.perf_counter() - started) * 1000),
            },
            attempt_id=context.attempt_id,
        )
        logger.info(
            "ask_expert invocation completed",
            extra={
                "event": "ask_expert.completed",
                "duration_ms": (time.perf_counter() - started) * 1000,
                "run_id": context.run_id,
                "attempt_id": context.attempt_id,
                "invocation_id": invocation.id,
                "conversation_id": context.conversation_id,
                "workspace_expert_id": execution.workspace_expert_id,
                "context": {**payload, "result_chars": len(result)},
            },
        )
        return result

    async def _child_request(
        self,
        context: AskExpertContext,
        execution: WorkspaceExpertExecution,
        invocation_id: str,
    ) -> RuntimeRequest:
        expert = SimpleNamespace(
            id=execution.workspace_expert_id,
            runtime_id=execution.workspace_expert_id,
            workspace_id=execution.workspace_id,
            scope_kind="workspace_expert",
            scope_id=execution.workspace_expert_id,
            kind="workspace_expert",
            name=execution.prompt.splitlines()[0][:120] if execution.prompt else execution.expert_id,
            model=execution.model,
            provider_id=execution.provider_id,
            thinking=execution.thinking,
            reasoning_level=execution.reasoning_level,
            prompt=execution.prompt,
            workspace=execution.workspace_root,
            agent_home=execution.runtime_home,
            runtime_revision=execution.runtime_revision,
            a2ui_enabled=False,
            memory_namespace=context.memory_namespace,
        )
        request = await self.runtime.prepare_request(expert)
        return replace(
            request,
            memory_namespace=context.memory_namespace,
            allow_ask_expert=False,
            run_context={
                "operation_id": context.operation_id,
                "run_id": context.run_id,
                "conversation_id": context.conversation_id,
                "attempt_id": context.attempt_id,
                "invocation_id": invocation_id,
                "workspace_expert_id": execution.workspace_expert_id,
            },
        )

    async def _consume_child(
        self,
        *,
        run: Any,
        request: RuntimeRequest,
        thread_id: str,
        task: str,
        state: _ChildState,
        payload: dict,
        attempt_id: str,
    ) -> None:
        async for event in self.runtime.stream(request, thread_id, run.id, task, None):
            event_type = str(event.get("type") or "")
            if event_type == "text":
                state.text.append(str(event.get("content") or ""))
            elif event_type == "usage":
                incoming = event.get("payload") or {}
                if isinstance(incoming, dict):
                    _merge_usage(state.usage, incoming)
            elif event_type in {"tool.started", "tool.completed", "tool.failed"}:
                child_payload = event.get("payload") or {}
                call_id = str(child_payload.get("tool_call_id") or "")
                if event_type == "tool.started" and call_id:
                    state.pending_tools.add(call_id)
                elif event_type in {"tool.completed", "tool.failed"} and call_id:
                    state.pending_tools.discard(call_id)
                await self.emit(
                    run,
                    "invocation." + event_type,
                    {**payload, **child_payload, "invocation_id": payload["invocation_id"]},
                    attempt_id=attempt_id,
                )
            elif event_type == "hitl_required":
                state.hitl_required = True
                return

    def _finish_sync(
        self,
        invocation_id: str,
        status: str,
        *,
        attempt_id: str,
        usage: dict | None = None,
        error: str | None = None,
    ) -> None:
        self.store.update_invocation(
            invocation_id,
            status=status,
            usage=usage or {},
            error=error,
            ended=True,
            expected_attempt_id=attempt_id,
        )

    async def _finish(
        self,
        invocation_id: str,
        status: str,
        *,
        attempt_id: str,
        usage: dict | None = None,
        error: str | None = None,
    ) -> None:
        await run_sqlite_write(
            self.write_worker,
            lambda: self._finish_sync(invocation_id, status, attempt_id=attempt_id, usage=usage, error=error),
        )

    @staticmethod
    def _payload(context: AskExpertContext, invocation: Any) -> dict:
        return {
            "run_id": context.run_id,
            "attempt_id": context.attempt_id,
            "invocation_id": invocation.id,
            "parent_invocation_id": invocation.parent_invocation_id,
            "workspace_expert_id": invocation.workspace_expert_id,
        }

    def has_unknown_side_effects(self, run_id: str, attempt_id: str | None = None) -> bool:
        for invocation in self.store.invocations_for_run(run_id):
            if invocation.status != "interrupted":
                continue
            if attempt_id is None or invocation.attempt_id == attempt_id:
                return True
        return False
