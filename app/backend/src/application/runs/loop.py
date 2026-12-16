from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import re
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any, Protocol

from application.runs.admission import RunAdmission
from application.runs.call_scope import CallScope, call_scope, check_call_allowed
from application.runs.change_set import ChangeSetLifecycle
from application.runs.expert import effective_expert
from application.runs.journal import EventJournal
from application.runs.ports import RuntimeAdapter, file_release
from application.sqlite_write_worker import (
    SQLiteWriteSettledCancelled,
    SQLiteWriteWorker,
    await_settled_task,
    run_sqlite_write,
)
from domain.conversation_inputs import RunControlCommand
from domain.execution import ACTIVE_STATUSES, TERMINAL_STATUSES
from domain.run_attempts import ClaimedResume, ResumeDecision
from domain.side_effect import FileRelease, tool_result_unknown
from domain.toolchain import SYSTEM_BIN_DIRS, ToolchainGrant
from errors import WorkbenchError
from logging_setup import current_request_ids, log_context, request_log_context
from runtime_request import runtime_memory_namespace

HitlNormalizer = Callable[[dict], dict]


class ExecutionLoopStore(Protocol):
    """一次 Run 执行循环所需的最小持久化能力；事务边界由注入实现负责。"""

    def get_run(self, run_id: str) -> Any: ...

    def execution_context_for_run(self, run_id: str) -> dict: ...

    def current_attempt_id(self, run_id: str) -> str | None: ...

    def has_unsettled_side_effects(self, run_id: str, attempt_id: str) -> bool: ...

    def attempt_unknown_side_effects(self, attempt_id: str) -> bool: ...

    def get_runtime_identity(
        self,
        runtime_id: str,
        *,
        scope_kind: str,
        scope_id: str | None = None,
        workspace_id: str | None = None,
    ) -> Any: ...

    def get_conversation(self, conversation_id: str) -> Any: ...

    def begin_stop(self, command: RunControlCommand) -> dict: ...

    def input_receipt(self, conversation_id: str, input_id: str) -> dict: ...

    def transition(
        self,
        run_id: str,
        expected: str | tuple[str, ...] | list[str] | set[str],
        target: str,
        error: str | None = None,
        *,
        unknown_side_effects: bool | None = None,
        expected_attempt_id: str | None = None,
    ) -> Any: ...

    def save_a2ui(self, run: Any, surface_id: str, payload: dict, *, attempt_id: str | None = None) -> Any: ...

    def create_pending_approval(self, run: Any, event: dict, *, attempt_id: str | None = None) -> dict: ...

    def file_side_effect_finisher(self, run_id: str, attempt_id: str, event_type: str, payload: dict): ...

    def approval_for_interrupt(self, run_id: str, interrupt_id: str) -> Any | None: ...

    def approval_action_hash(
        self,
        run_id: str,
        interrupt_id: str,
        action_payload: dict,
        config_hash: str,
        runtime_revision: int,
    ) -> str: ...

    def save_artifact(
        self,
        run: Any,
        runtime_id: str,
        name: str,
        relative_path: str,
        content_type: str,
        size: int,
        *,
        root_kind: str = "agent_home",
        content_hash: str | None = None,
        attempt_id: str | None = None,
    ) -> Any: ...

    def record_usage(
        self, run_id: str, usage: dict, call_id: str | None = None, *, attempt_id: str | None = None
    ) -> Any: ...

    def complete_message(self, run: Any, content: str, *, attempt_id: str | None = None) -> Any: ...

    def pending_shell_approval_payload(self, run_id: str) -> dict | None: ...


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


def _run_ids(run, attempt_id: str | None) -> dict[str, str | None]:
    return {
        "run_id": run.id,
        "attempt_id": attempt_id,
        "conversation_id": run.conversation_id,
        "operation_id": run.operation_id,
    }


@dataclass
class _ToolOutcome:
    pending: set[tuple[str, str]] = field(default_factory=set)
    failed_calls: set[str] = field(default_factory=set)
    last_failed: bool = False
    permanent_failure: bool = False
    unknown: bool = False

    def record(self, kind: str, payload: dict) -> None:
        call_id = str(payload.get("tool_call_id") or "")
        # Host execution 和 Agent 投影可能使用相同 call_id，分别核对结算。
        key = (call_id, str(payload.get("execution_id") or ""))
        if kind == "tool.started":
            self.pending.add(key)
            return
        if kind not in {"tool.completed", "tool.failed"}:
            return
        self.pending.discard(key)
        if payload.get("name") == "ask_expert":
            return
        self.unknown |= tool_result_unknown(payload)
        # 审批恢复流可能附带无实际调用 ID 的 index 占位投影，不能用它证明自修。
        attributed = bool(call_id) and not call_id.startswith("index:")
        if kind == "tool.completed" and not attributed:
            return
        self.last_failed = kind == "tool.failed"
        if self.last_failed:
            if call_id:
                self.failed_calls.add(call_id)
            # 无法归因、存储失败或未结算的调用均不能由后续普通成功覆盖。
            codes = (payload.get("error"), payload.get("error_code"))
            self.permanent_failure |= (
                not attributed
                or bool(payload.get("spool_errors"))
                or any(
                    code in ("execution_artifact_failed", "tool_incomplete", "execution_unsettled", "storage_failed")
                    for code in codes
                )
            )


@dataclass(frozen=True, slots=True)
class _SavedA2UI:
    id: str

    @classmethod
    def from_record(cls, record: Any) -> _SavedA2UI:
        return cls(id=record.id)


@dataclass(frozen=True, slots=True)
class _SavedArtifact:
    id: str
    name: str
    root_kind: str
    relative_path: str
    content_type: str
    size: int
    content_hash: str | None

    @classmethod
    def from_record(cls, record: Any) -> _SavedArtifact:
        return cls(
            id=record.id,
            name=record.name,
            root_kind=record.root_kind,
            relative_path=record.relative_path,
            content_type=record.content_type,
            size=record.size,
            content_hash=record.content_hash,
        )


@dataclass(frozen=True, slots=True)
class _SavedMessage:
    id: str
    content: str

    @classmethod
    def from_record(cls, record: Any) -> _SavedMessage:
        return cls(id=record.id, content=record.content)


@dataclass(frozen=True, slots=True)
class _WorkerRunSnapshot:
    id: str
    status: str
    seq: int

    @classmethod
    def from_record(cls, record: Any) -> _WorkerRunSnapshot | None:
        if record is None:
            return None
        return cls(id=record.id, status=record.status, seq=record.seq)


@dataclass(slots=True)
class _StopState:
    # 同一 Attempt 的停止可跨多次终态写入尝试，只有在途任务由并发请求共享。
    reason: str
    operation_id: str | None
    task: asyncio.Task[None] | None = None
    drained: bool = False
    unknown: bool = False


class ExecutionLoop:
    """一次 Run 的流消费、draft、取消和终态结算；不拥有事件缓冲或 HTTP。"""

    def __init__(
        self,
        store: ExecutionLoopStore,
        runtime: RuntimeAdapter,
        journal: EventJournal,
        normalize_hitl_event: HitlNormalizer,
        cancel_timeout_seconds: float = 1.0,
        ask_expert: Any | None = None,
        change_sets: ChangeSetLifecycle | None = None,
        write_worker: SQLiteWriteWorker | None = None,
        admission: RunAdmission | None = None,
    ):
        self.store = store
        self.runtime = runtime
        self.journal = journal
        self.normalize_hitl_event = normalize_hitl_event
        self.cancel_timeout_seconds = cancel_timeout_seconds
        self.ask_expert = ask_expert
        self.change_sets = change_sets
        self.write_worker = write_worker
        self.tasks: dict[str, asyncio.Task] = {}
        self.drafts: dict[str, str] = defaultdict(str)
        self.pending_tool_calls: dict[str, set[str]] = defaultdict(set)
        self._terminal_locks: dict[str, asyncio.Lock] = {}
        self._scopes: dict[tuple[str, str], CallScope] = {}
        self._stops: dict[tuple[str, str], _StopState] = {}
        self._approval_request_ids: dict[str, tuple[str | None, str | None]] = {}
        self.closing = False
        self.admission = admission

    def start_run(self, run_id: str, message: str | None, resume_decision: ResumeDecision | None = None) -> None:
        if run_id in self.tasks and not self.tasks[run_id].done():
            raise WorkbenchError("run_already_active", "Run 已在执行")
        attempt_id = self.store.current_attempt_id(run_id)
        if resume_decision is None:
            self.drafts.pop(run_id, None)
            self.pending_tool_calls.pop(run_id, None)
        task = asyncio.create_task(self._execute(run_id, attempt_id, message, resume_decision))
        self.tasks[run_id] = task
        self._approval_request_ids[run_id] = current_request_ids()

    async def _fail_snapshot(self, run, code: str, detail: str, *, attempt_id: str) -> None:
        """Snapshot 事实不完整或 hash 不符时结算 failed，禁止回退 live 配置。"""
        message = f"{code}: {detail}"
        try:
            await self._settle_terminal(
                run,
                "failed",
                message,
                {"status": "failed", "message": message},
                attempt_id=attempt_id,
            )
        finally:
            self.tasks.pop(run.id, None)

    async def _execute(
        self, run_id: str, expected_attempt_id: str, message: str | None, resume_decision: ResumeDecision | None
    ) -> None:
        context = self.store.execution_context_for_run(run_id)
        run = context["run"]
        attempt = context["attempt"]
        if (
            attempt.id != expected_attempt_id
            or run.status != ("waiting_for_approval" if resume_decision is not None else "pending")
            or not isinstance(resume_decision, (ClaimedResume, str, type(None)))
            or (isinstance(resume_decision, ClaimedResume) and resume_decision.attempt_id != attempt.id)
            or (isinstance(resume_decision, str) and attempt.attempt_no != 1)
        ):
            # 领取后可能已经中断并重试，旧授权不能启动新的 Attempt。
            self.tasks.pop(run_id, None)
            return
        # 本任务固定执行身份只经显式参数传递，不能写到 ORM Record 的动态属性。
        with log_context(**_run_ids(run, attempt.id)):
            await self._execute_snapshot(
                run, attempt, context["snapshot"], message, resume_decision, toolchain=context.get("toolchain")
            )

    async def _execute_snapshot(
        self, run, attempt, snapshot, message: str | None, resume_decision: ResumeDecision | None, *, toolchain
    ) -> None:
        expert = self.store.get_runtime_identity(
            snapshot.runtime_id,
            scope_kind=snapshot.scope_kind,
            scope_id=snapshot.scope_id,
            workspace_id=snapshot.workspace_id,
        )
        # 执行只消费 Attempt 的不可变 Snapshot；路径、模型与策略不从当前配置漂移。
        expert = replace(
            expert,
            workspace=snapshot.working_root or expert.workspace,
            agent_home=snapshot.runtime_home or expert.agent_home,
            provider_id=snapshot.provider_id,
            model=snapshot.model or expert.model,
            thinking=snapshot.thinking,
            reasoning_level=snapshot.reasoning_level,
            runtime_revision=snapshot.runtime_revision,
            a2ui_enabled=bool(snapshot.a2ui_enabled),
        )
        runtime_view = SimpleNamespace(
            shell_granted=isinstance(toolchain, ToolchainGrant)
            and toolchain.manifest_hash == getattr(snapshot, "toolchain_manifest_hash", "")
            and SYSTEM_BIN_DIRS.isdisjoint(toolchain.path),
            id=run.id,
            conversation_id=run.conversation_id,
            operation_id=run.operation_id,
            workspace_id=snapshot.workspace_id,
            runtime_id=snapshot.runtime_id,
            provider_id=snapshot.provider_id,
            model=snapshot.model,
            thinking=snapshot.thinking,
            reasoning_level=snapshot.reasoning_level,
            runtime_revision=snapshot.runtime_revision,
            config_hash=snapshot.config_hash,
            a2ui_enabled=bool(snapshot.a2ui_enabled),
        )
        # WorkspaceExpert 必须显式继承 Workspace 共享 namespace；Workspace/Expert
        # 直属保持既有稳定 runtime namespace，避免旧 Snapshot 的展示标签改变重试行为。
        memory_namespace = (
            snapshot.memory_namespace
            if snapshot.scope_kind == "workspace_expert"
            else runtime_memory_namespace(snapshot.runtime_id)
        )
        if not snapshot.system_prompt:
            await self._fail_snapshot(
                run,
                "execution_snapshot_prompt_missing",
                "ExecutionSnapshot 缺少冻结 prompt，拒绝回退 live Expert",
                attempt_id=attempt.id,
            )
            return
        actual_prompt_hash = hashlib.sha256(snapshot.system_prompt.encode("utf-8")).hexdigest()
        if snapshot.prompt_hash != actual_prompt_hash:
            await self._fail_snapshot(
                run,
                "execution_snapshot_prompt_hash_mismatch",
                "ExecutionSnapshot prompt 与冻结 hash 不一致",
                attempt_id=attempt.id,
            )
            return
        runtime_request = replace(
            self.runtime.request_from_run(
                runtime_view,
                expert,
                system_prompt=snapshot.system_prompt,
            ),
            attempt_id=attempt.id,
            memory_namespace=memory_namespace,
            allow_ask_expert=snapshot.scope_kind == "workspace",
        )

        async def release(thread_id: str, payload: dict, arguments_hash: str) -> None:
            if (
                thread_id != run.conversation_id
                or not isinstance(resume_decision, ClaimedResume)
                or resume_decision.decision != "approve"
            ):
                raise WorkbenchError("approval_target_mismatch", "文件写缺少当前主调用审批")
            await self.journal.emit(
                run,
                "tool.started",
                payload,
                attempt_id=attempt.id,
                extra_append=FileRelease(resume_decision.interrupt_id, arguments_hash),
            )
            check_call_allowed()

        key = (run.id, attempt.id)
        scope = self._scopes[key] = CallScope(self._scopes.get(key))
        binding = call_scope.set(scope)
        token = file_release.set(release)
        try:
            await self._execute_run(run, runtime_request, message, resume_decision, attempt_id=attempt.id)
        finally:
            scope.stopping = True
            call_scope.reset(binding)
            file_release.reset(token)
            if self.store.get_run(run.id).status not in {"waiting_for_approval", "cancelling"}:
                self._scopes.pop(key, None)

    async def _execute_run(
        self, run, runtime_request, message: str | None, resume_decision: ResumeDecision | None, *, attempt_id: str
    ) -> None:
        initial = resume_decision is None
        started = time.perf_counter()
        logger.info(
            "run starting",
            extra={"event": "run.started", "context": {"resume": not initial}},
        )
        try:
            try:
                await run_sqlite_write(
                    self.write_worker,
                    lambda: _WorkerRunSnapshot.from_record(
                        self.store.transition(
                            run.id,
                            "pending" if initial else "waiting_for_approval",
                            "running",
                            expected_attempt_id=attempt_id,
                        )
                    ),
                )
            except WorkbenchError as exc:
                if exc.code != "run_status_conflict":
                    raise
                return
            if initial:
                await self.journal.emit(run, "run.started", {"status": "running"}, attempt_id=attempt_id)
            if (run.id, attempt_id) in self._stops:
                return
            paused = await self._consume_stream(run, runtime_request, message, resume_decision, attempt_id, started)
            if paused:
                return
            current = self.store.get_run(run.id)
            if current.status == "cancelling":
                return
            # 跨审批恢复按持久序号重建，忽略重试前的 Attempt。读取失败进入异常结算。
            outcome = _ToolOutcome()
            for event in self.journal.store.durable_events(run.id, 0):
                if event.attempt_id == attempt_id and event.type.startswith("tool."):
                    outcome.record(event.type, event.payload)
            if (
                outcome.last_failed or outcome.permanent_failure or outcome.unknown
            ) and not self._has_unknown_invocation(run.id, attempt_id):
                await self._settle_terminal(
                    run,
                    "failed",
                    "工具执行失败，运行终止",
                    {
                        "status": "failed",
                        "reason": "tool_failed",
                        "error_code": "tool_execution_failed",
                        "tool_call_ids": sorted(outcome.failed_calls),
                        "unknown_side_effects": outcome.unknown or bool(outcome.pending),
                    },
                    attempt_id=attempt_id,
                )
                return
            if (
                outcome.pending
                or self.pending_tool_calls.get(run.id)
                or self.store.has_unsettled_side_effects(run.id, attempt_id)
            ):
                # 工具已接受但没有结果：不能伪装为成功，也不得自动重放非幂等副作用。
                await self._settle_terminal(
                    run,
                    "interrupted",
                    "工具已接受但结果未知，运行标为 interrupted",
                    {"status": "interrupted", "reason": "unknown_tool_result", "unknown_side_effects": True},
                    attempt_id=attempt_id,
                )
                return
            if self._has_unknown_invocation(run.id, attempt_id):
                await self._settle_terminal(
                    run,
                    "interrupted",
                    "子调用工具结果未知，运行标为 interrupted",
                    {
                        "status": "interrupted",
                        "reason": "unknown_invocation_side_effects",
                        "unknown_side_effects": True,
                    },
                    attempt_id=attempt_id,
                )
                return
            if self.drafts.get(run.id):
                saved = await run_sqlite_write(
                    self.write_worker,
                    lambda: _SavedMessage.from_record(
                        self.store.complete_message(run, self.drafts[run.id], attempt_id=attempt_id)
                    ),
                )
                await self.journal.emit(
                    run, "message.completed", {"id": saved.id, "content": saved.content}, attempt_id=attempt_id
                )
            self.drafts.pop(run.id, None)
            await self._settle_terminal(run, "succeeded", None, {"status": "succeeded"}, attempt_id=attempt_id)
        except asyncio.CancelledError:
            if (run.id, attempt_id) in self._stops:
                return
            target = "interrupted" if self.closing or self.pending_tool_calls.get(run.id) else "cancelled"
            await self._settle_cancel(
                run, "host_closing" if self.closing else "cancel_requested", target, attempt_id=attempt_id
            )
        except Exception as exc:
            message = safe_error(exc)
            current = self.store.get_run(run.id)
            if current.status == "cancelling":
                if scope := call_scope.get():
                    scope.cleanup_failed = True
                return
            elif self._has_unknown_invocation(run.id, attempt_id):
                await self._settle_terminal(
                    run,
                    "interrupted",
                    "子调用工具结果未知，运行标为 interrupted",
                    {
                        "status": "interrupted",
                        "reason": "unknown_invocation_side_effects",
                        "unknown_side_effects": True,
                    },
                    attempt_id=attempt_id,
                )
            else:
                await self._settle_terminal(
                    run, "failed", message, {"status": "failed", "message": message}, attempt_id=attempt_id
                )

        finally:
            if self.tasks.get(run.id) is asyncio.current_task():
                self.tasks.pop(run.id, None)
            if (run.id, attempt_id) not in self._stops and self.store.current_attempt_id(run.id) == attempt_id:
                status = self.store.get_run(run.id).status
                if status != "cancelling":
                    self.pending_tool_calls.pop(run.id, None)
                if status not in {"waiting_for_approval", "cancelling"}:
                    self._approval_request_ids.pop(run.id, None)

    async def _consume_stream(self, run, runtime_request, message, resume_decision, attempt_id, started) -> bool:
        """在 executor 内关流，HITL 提前返回也须等待生成器 finally 和在途清理。"""
        first_delta_logged = False
        stream = self.runtime.stream(runtime_request, run.conversation_id, run.id, message, resume_decision)
        scope = call_scope.get()
        assert scope is not None
        async with contextlib.aclosing(scope.events(stream)) as events:
            async for event in events:
                event_type = event.get("type")
                if (run.id, attempt_id) in self._stops and event_type not in ("tool.completed", "tool.failed", "usage"):
                    continue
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
                    await self.journal.emit(run, "message.reasoning", {"text": text}, attempt_id=attempt_id)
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
                    await self.journal.emit(run, "message.delta", {"text": text}, attempt_id=attempt_id)
                elif event_type == "a2ui":
                    for payload in event.get("messages", []):
                        surface = payload.get("createSurface", {}).get("surfaceId", run.id)
                        saved = await run_sqlite_write(
                            self.write_worker,
                            lambda surface=surface, payload=payload: _SavedA2UI.from_record(
                                self.store.save_a2ui(run, surface, payload, attempt_id=attempt_id)
                            ),
                        )
                        await self.journal.emit(
                            run,
                            "a2ui.message",
                            {"id": saved.id, "surface_id": surface, "message": payload},
                            attempt_id=attempt_id,
                        )
                elif event_type == "a2ui_error":
                    await self.journal.emit(
                        run,
                        "a2ui.error",
                        {"message": str(event.get("message", "A2UI 解析失败"))},
                        attempt_id=attempt_id,
                    )
                elif event_type == "hitl_required":
                    try:
                        approval = await run_sqlite_write(
                            self.write_worker,
                            lambda event=event: self.store.create_pending_approval(run, event, attempt_id=attempt_id),
                        )
                    except WorkbenchError as exc:
                        if exc.code != "approval_already_exists":
                            raise
                        existing = self.store.approval_for_interrupt(run.id, str(event.get("approval_id") or ""))
                        if (
                            existing is None
                            or existing.attempt_id != attempt_id
                            or existing.status not in ("responding", "resolved")
                        ):
                            raise
                        replayed = self.normalize_hitl_event(event)["action_payload"]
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
                    await self.journal.emit(
                        run,
                        "approval.required",
                        self.store.pending_shell_approval_payload(run.id) or approval,
                        attempt_id=attempt_id,
                    )
                    # 等待审批时执行任务退出，仅保留取消结算所需的请求关联。
                    if not self.closing:
                        self._approval_request_ids[run.id] = current_request_ids()
                    return True
                elif event_type == "artifact":
                    saved = await run_sqlite_write(
                        self.write_worker,
                        lambda event=event: _SavedArtifact.from_record(
                            self.store.save_artifact(
                                run,
                                runtime_request.runtime_id,
                                event["name"],
                                event["relative_path"],
                                event["content_type"],
                                event["size"],
                                root_kind=str(event.get("root_kind") or "workspace"),
                                content_hash=event.get("content_hash"),
                                attempt_id=attempt_id,
                            )
                        ),
                    )
                    await self.journal.emit(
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
                        attempt_id=attempt_id,
                    )
                elif event_type == "usage":
                    payload = event.get("payload") or {}
                    await run_sqlite_write(
                        self.write_worker,
                        lambda payload=payload: _WorkerRunSnapshot.from_record(
                            self.store.record_usage(
                                run.id,
                                payload,
                                call_id=payload.get("call_id"),
                                attempt_id=attempt_id,
                            )
                        ),
                    )
                elif event_type and event_type.startswith("tool."):
                    payload = event.get("payload", {})
                    call_id = str(payload.get("tool_call_id") or "")
                    if call_id:
                        if event_type == "tool.started":
                            self.pending_tool_calls[run.id].add(call_id)
                        elif event_type in ("tool.completed", "tool.failed"):
                            self.pending_tool_calls[run.id].discard(call_id)
                    await self.journal.emit(
                        run,
                        event_type,
                        payload,
                        attempt_id=attempt_id,
                        extra_append=self.store.file_side_effect_finisher(run.id, attempt_id, event_type, payload),
                    )
        return False

    async def wait_for_settlement(self, run_id: str) -> None:
        # 终态写入可见时，对账和事件发布仍持有此锁。等待时不能持会话锁。
        async with self._terminal_lock(run_id):
            stops = [stop.task for (owner, _), stop in self._stops.items() if owner == run_id and stop.task is not None]
        for task in stops:
            await await_settled_task(task)

    def _terminal_lock(self, run_id: str) -> asyncio.Lock:
        return self._terminal_locks.setdefault(run_id, asyncio.Lock())

    def _pending_publication(self, run_id: str):
        pending = getattr(self.journal, "pending_publication", None)
        return pending(run_id) if callable(pending) else contextlib.nullcontext()

    async def _await_shielded_finalize(self, run, outcome: str, attempt_id: str | None) -> bool:
        """终态结算任务不可被再次取消；取消只打断等待，不打断证据写入。"""
        task = asyncio.create_task(self._finalize_change_set(run, outcome, attempt_id))
        return await await_settled_task(task)

    async def _settle_terminal(
        self, run, target: str, error: str | None, payload: dict, *, attempt_id: str | None = None
    ) -> bool:
        async with self._terminal_lock(run.id):
            if attempt_id is None:
                attempt_id = self.store.current_attempt_id(run.id)
            current = self.store.get_run(run.id)
            if (
                current.status in TERMINAL_STATUSES
                or current.status == "cancelling"
                or self.store.current_attempt_id(run.id) != attempt_id
            ):
                return False
            # 证据必须先于终态提交；此窗口内 Run 仍 active，retry 会被拒绝。
            await self._await_shielded_finalize(run, target, attempt_id)
            if self.store.get_run(run.id).status == "cancelling":
                return False
            with self._pending_publication(run.id):
                completion = asyncio.create_task(self._commit_terminal(run, target, error, payload, attempt_id))
                return await await_settled_task(completion)

    async def _commit_terminal(self, run, target, error, payload, attempt_id) -> bool:
        admission = self.admission if target == "succeeded" else None
        guard = admission.locked_conversations({run.conversation_id}) if admission else contextlib.nullcontext()
        promoted = None
        async with guard:
            try:
                await run_sqlite_write(
                    self.write_worker,
                    lambda: _WorkerRunSnapshot.from_record(
                        self.store.transition(
                            run.id,
                            ACTIVE_STATUSES,
                            target,
                            error,
                            unknown_side_effects=bool(payload.get("unknown_side_effects")),
                            expected_attempt_id=attempt_id,
                        )
                    ),
                )
            except SQLiteWriteSettledCancelled:
                # transition 已经提交；取消不能跳过后续清理与终态事件。
                pass
            except WorkbenchError as exc:
                if exc.code != "run_status_conflict":
                    raise
                logger.warning(
                    "terminal transition rejected",
                    extra={"event": "run.transition_rejected", "context": {"run_id": run.id, "target": target}},
                )
                return False
            if admission is not None and not self.closing:
                try:
                    promoted = await admission.promote_locked(run, attempt_id)
                except Exception as exc:
                    # SQL 异常可能含输入正文和冻结配置，日志只记类型和父执行身份。
                    logger.error(
                        "queued input promotion failed",
                        extra={
                            "event": "queue.promotion_failed",
                            **_run_ids(run, attempt_id),
                            "context": {"error_type": type(exc).__name__},
                        },
                    )
        # 先释放会话锁再获取事件发布锁，避免与 Resume 的加锁顺序相反。
        try:
            return await self._finish_terminal_after_commit(run, target, payload, attempt_id)
        finally:
            self._start_promoted_run(promoted)

    async def _finish_terminal_after_commit(self, run, target: str, payload: dict, attempt_id: str) -> bool:
        await self._reconcile_change_set_outcome(run, attempt_id, target)
        if self.store.current_attempt_id(run.id) != attempt_id:
            return False
        if target == "succeeded":
            logger.info("run completed", extra={"event": "run.completed"})
        if target == "failed":
            if self.store.attempt_unknown_side_effects(attempt_id):
                payload["unknown_side_effects"] = True
            logger.error("run failed", extra={"event": "run.failed", "error_code": "RUN_FAILED"})
        await self.journal.emit(
            run,
            "run." + ("completed" if target == "succeeded" else target),
            payload,
            attempt_id=attempt_id,
            allow_historical_attempt=True,
        )
        return True

    def _start_promoted_run(self, promoted) -> None:
        if promoted is None or self.closing:
            return
        next_run, message = promoted
        self.start_run(next_run.id, message)
        logger.info("queued input consumed", extra={"event": "queue.consumed", "context": {"target": next_run.id}})

    async def _reconcile_change_set_outcome(self, run, attempt_id: str | None, outcome: str) -> None:
        if self.change_sets is None or not attempt_id:
            return
        reconcile = getattr(self.change_sets, "reconcile_outcome", None)
        if not callable(reconcile):
            return
        try:
            await reconcile(run, attempt_id, outcome)
        except Exception:
            logger.exception(
                "change set outcome reconciliation failed",
                extra={"event": "change_set.reconcile_failed"},
            )

    async def _finalize_change_set(self, run, outcome: str, attempt_id: str | None = None) -> bool:
        if self.change_sets is None:
            return True
        attempt_id = attempt_id or self.store.current_attempt_id(run.id)
        if not attempt_id:
            return False
        checker = getattr(self.store, "change_set_finalize_failed_exists", None)
        try:
            await self.change_sets.finalize_run(run, attempt_id, outcome)
            return not (callable(checker) and checker(run.id, attempt_id))
        except Exception:
            logger.exception("change set finalization failed", extra={"event": "change_set.finalize_failed"})
            if callable(checker) and checker(run.id, attempt_id):
                return False
            try:
                await self.journal.emit(
                    run,
                    "change_set.finalize_failed",
                    {
                        "status": "failed",
                        "reason": "change_set_finalize_failed",
                        "error_code": "change_set_lifecycle_exception",
                        "limitation": "finalize_failed",
                    },
                    attempt_id=attempt_id,
                    allow_historical_attempt=True,
                )
            except Exception:
                logger.exception(
                    "change set fallback failure event failed",
                    extra={"event": "change_set.event_failed"},
                )
            return False

    def _has_unknown_invocation(self, run_id: str, attempt_id: str) -> bool:
        checker = getattr(self.ask_expert, "has_unknown_side_effects", None)
        if not callable(checker):
            return False
        return bool(checker(run_id, attempt_id))

    async def _settle_cancel(
        self, run, reason: str, target: str | None = None, *, attempt_id: str | None = None
    ) -> bool:
        async with self._terminal_lock(run.id):
            if attempt_id is None:
                attempt_id = self.store.current_attempt_id(run.id)
            if (
                self.store.get_run(run.id).status in TERMINAL_STATUSES
                or self.store.current_attempt_id(run.id) != attempt_id
            ):
                return False
            stop = self._stops.get((run.id, attempt_id))
            expected = "cancelling" if stop else ACTIVE_STATUSES
            resolved = target or ("interrupted" if self.pending_tool_calls.get(run.id) else "cancelled")
            # Host Shell 由 Journal 直接发布，不一定出现在 runtime 的 pending_tool_calls。
            if self._has_unknown_invocation(run.id, attempt_id) or self.store.has_unsettled_side_effects(
                run.id, attempt_id
            ):
                resolved = "interrupted"
            unknown = resolved == "interrupted"
            error = "工具已接受但结果未知，不能确认副作用是否完成" if unknown else None
            if reason == "interrupt_requested":
                resolved = "interrupted"
                error = error or "用户中断执行"
            payload = {"status": resolved, "reason": reason}
            if unknown:
                payload["unknown_side_effects"] = True
            if not await self._await_shielded_finalize(run, resolved, attempt_id):
                resolved = payload["status"] = "interrupted"
                payload["unknown_side_effects"] = True
                error = "变更证据结算未完成，请先对账"
            if stop and payload.get("unknown_side_effects"):
                stop.unknown = True
            if self.store.get_run(run.id).status in TERMINAL_STATUSES:
                return False
            with self._pending_publication(run.id):
                try:
                    committed = await run_sqlite_write(
                        self.write_worker,
                        lambda: _WorkerRunSnapshot.from_record(
                            self.store.transition(
                                run.id,
                                expected,
                                resolved,
                                error,
                                unknown_side_effects=bool(payload.get("unknown_side_effects")),
                                expected_attempt_id=attempt_id,
                            )
                        ),
                    )
                except SQLiteWriteSettledCancelled as exc:
                    committed = exc.result
                except WorkbenchError as exc:
                    if exc.code != "run_status_conflict":
                        raise
                    current = self.store.get_run(run.id)
                    if current.status in TERMINAL_STATUSES:
                        return False
                    raise
                if committed is not None and expected == "cancelling":
                    resolved = payload["status"] = committed.status
                    if self.store.attempt_unknown_side_effects(attempt_id):
                        payload["unknown_side_effects"] = True
                completion = asyncio.create_task(
                    self._finish_cancel_after_commit(run, resolved, reason, payload, attempt_id)
                )
                return await await_settled_task(completion)

    async def _finish_cancel_after_commit(
        self, run, resolved: str, reason: str, payload: dict, attempt_id: str
    ) -> bool:
        await self._reconcile_change_set_outcome(run, attempt_id, resolved)
        if self.store.current_attempt_id(run.id) != attempt_id:
            return False

        self.drafts.pop(run.id, None)
        logger.info("run %s", resolved, extra={"event": "run." + resolved, "context": {"reason": reason}})
        await self.journal.emit(
            run,
            "run." + resolved,
            payload,
            attempt_id=attempt_id,
            allow_historical_attempt=True,
        )
        return True

    async def interrupt(self, run_id: str, attempt_id: str) -> None:
        await self._stop(run_id, attempt_id, interrupt=True)

    async def cancel(self, run_id: str, attempt_id: str | None = None) -> None:
        await self._stop(run_id, attempt_id or self.store.current_attempt_id(run_id), interrupt=False)

    async def stop_control(self, command: RunControlCommand) -> dict:
        receipt = await self._stop(
            command.target_run_id, command.target_attempt_id, interrupt=command.kind == "interrupt", command=command
        )
        assert receipt is not None
        return receipt

    async def _stop(
        self, run_id: str, attempt_id: str, *, interrupt: bool, command: RunControlCommand | None = None
    ) -> dict | None:
        key = (run_id, attempt_id)
        cancellation = None
        receipt = None
        async with self._terminal_lock(run_id):
            run = self.store.get_run(run_id)
            if command is not None:
                try:
                    receipt = await run_sqlite_write(self.write_worker, lambda: self.store.begin_stop(command))
                except SQLiteWriteSettledCancelled as exc:
                    cancellation = exc
                    receipt = exc.result
                if receipt["status"] != "cancelling":
                    if cancellation is not None:
                        raise cancellation
                    return receipt
            elif attempt_id != self.store.current_attempt_id(run_id):
                raise WorkbenchError("control_target_conflict", "停止目标已不是当前 Attempt")
            stop = self._stops.get(key)
            if stop is None:
                if run.status in TERMINAL_STATUSES:
                    return
                if command is None and run.status != "cancelling":
                    try:
                        await run_sqlite_write(
                            self.write_worker,
                            lambda: _WorkerRunSnapshot.from_record(
                                self.store.transition(
                                    run_id, ACTIVE_STATUSES, "cancelling", expected_attempt_id=attempt_id
                                )
                            ),
                        )
                    except SQLiteWriteSettledCancelled as exc:
                        cancellation = exc
                if scope := self._scopes.get(key):
                    scope.stopping = True
                stop = self._stops[key] = _StopState(
                    reason="interrupt_requested" if interrupt else "cancel_requested",
                    operation_id=command.operation_id if command else run.operation_id,
                )
            if stop.task is None:
                ids = _run_ids(run, attempt_id)
                ids["operation_id"] = stop.operation_id
                with log_context(**ids):
                    stop.task = asyncio.create_task(self._cancel_runtime(run, attempt_id, stop))
            task = stop.task
        await await_settled_task(task)
        if cancellation is not None:
            raise cancellation
        if receipt is not None:
            final = self.store.input_receipt(run.conversation_id, receipt["id"])
            return {**final, "idempotent_replay": receipt["idempotent_replay"]}
        return None

    async def _cancel_runtime(self, run, attempt_id: str, stop: _StopState) -> None:
        key = (run.id, attempt_id)
        try:
            if not stop.drained:
                await self._drain_runtime(run, self._scopes.get(key), stop)
                stop.drained = True
            request_ids = self._approval_request_ids.get(run.id, (None, None))
            with request_log_context(*request_ids), log_context(operation_id=run.operation_id):
                await self._settle_cancel(
                    run, stop.reason, "interrupted" if stop.unknown else None, attempt_id=attempt_id
                )
        finally:
            # 终态事务未提交时只释放任务。重放沿用首次停止和清理证据，不重复调用 Runtime。
            stop.task = None
            current = self.store.current_attempt_id(run.id) == attempt_id
            if not current or self.store.get_run(run.id).status in TERMINAL_STATUSES:
                self._stops.pop(key, None)
                self._scopes.pop(key, None)
                if current:
                    self._approval_request_ids.pop(run.id, None)
                    self.pending_tool_calls.pop(run.id, None)

    async def _drain_runtime(self, run, scope: CallScope | None, stop: _StopState) -> None:
        task = self.tasks.get(run.id)
        logger.info("run stop requested", extra={"event": "run." + stop.reason})
        if task is not None or scope is not None:
            conversation = self.store.get_conversation(run.conversation_id)
            expert = effective_expert(self.store.runtime_identity_for_conversation(conversation), conversation)
            try:
                self.runtime.cancel(expert, run.conversation_id)
            except Exception:
                stop.unknown = True
                logger.exception("runtime cancel failed", extra={"event": "run.cancel_runtime_failed"})
        if task and not task.done():
            # 先等 Runtime 协作停止；超过有界窗口才取消 Host task 兜底。
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=self.cancel_timeout_seconds)
            except TimeoutError:
                if scope is None or not scope.closing_stream:
                    if scope is not None and scope.reading_stream:
                        # 拉取可能正在执行自然关流，强制打断后 aclose 成功也不能证明清理已完成。
                        scope.cleanup_failed = True
                    logger.warning(
                        "runtime cancel exceeded grace; cancelling host task",
                        extra={"event": "run.cancel_timeout"},
                    )
                    task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        if scope is not None:
            await scope.drain(self.cancel_timeout_seconds)
            stop.unknown |= scope.cleanup_failed

    async def close(self) -> None:
        self.closing = True
        self._approval_request_ids.clear()
        run_ids = list(self.tasks)
        tasks = list(self.tasks.values())
        for run_id in run_ids:
            ids = {"run_id": run_id}
            try:
                run = self.store.get_run(run_id)
                ids = _run_ids(run, self.store.current_attempt_id(run_id))
                conversation = self.store.get_conversation(run.conversation_id)
                expert = effective_expert(self.store.runtime_identity_for_conversation(conversation), conversation)
                self.runtime.cancel(expert, run.conversation_id)
            except Exception:
                logger.exception(
                    "runtime cancel failed during close", extra={"event": "run.cancel_runtime_failed", **ids}
                )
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
                attempt_id = self.store.current_attempt_id(run_id)
                with log_context(**_run_ids(run, attempt_id)):
                    await self._settle_cancel(run, "host_closing", "interrupted", attempt_id=attempt_id)
        await self.runtime.close()
