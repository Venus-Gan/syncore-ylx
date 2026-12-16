from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import bindparam, desc, exists, inspect, select, text, update
from sqlalchemy.orm import Session, undefer

from db_models import (
    AgentInvocationRecord,
    ApprovalRecord,
    ConversationRecord,
    ExecutionSnapshotRecord,
    RunAttemptRecord,
    RunEventRecord,
    RunRecord,
    WorkspaceExpertRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
)
from domain.execution import (
    ACTIVE_STATUSES,
    DEFAULT_RUN_STATUS,
    RUN_STATUSES,
    RUN_TRANSITIONS,
    TERMINAL_STATUSES,
    run_transition_sources,
)
from domain.run_attempts import ACTIVE_ATTEMPT_STATUSES, ACTIVE_INVOCATION_STATUSES
from domain.side_effect import tool_result_unknown
from errors import ConflictError, WorkbenchError


@dataclass(frozen=True)
class ConversationRunStatus:
    active_run_status: str | None
    latest_run_status: str | None


def project_conversation_run_status(statuses: Iterable[str]) -> ConversationRunStatus:
    """从按 created_at 倒序排列的 Run 状态中投影活动状态与最近终态。"""
    ordered = tuple(statuses)
    active = next((status for status in ordered if status in ACTIVE_STATUSES), None)
    latest_terminal = next((status for status in ordered if status in TERMINAL_STATUSES), None)
    return ConversationRunStatus(active_run_status=active, latest_run_status=latest_terminal)


class RunRepository:
    """Run 聚合的持久化与状态迁移细节；事务由调用方持有。"""

    def get(self, session: Session, run_id: str) -> RunRecord:
        run = session.get(RunRecord, run_id)
        if run is None:
            raise WorkbenchError("run_not_found", "Run 不存在", 404)
        self.attach_compositions(session, [run])
        return run

    def find_by_operation(self, session: Session, conversation_id: str, operation_id: str) -> RunRecord | None:
        run = session.scalar(
            select(RunRecord).where(
                RunRecord.conversation_id == conversation_id,
                RunRecord.operation_id == operation_id,
            )
        )
        if run is not None:
            self.attach_compositions(session, [run])
        return run

    def active_for_conversation(self, session: Session, conversation_id: str) -> RunRecord | None:
        return session.scalar(
            select(RunRecord).where(
                RunRecord.conversation_id == conversation_id,
                RunRecord.status.in_(ACTIVE_STATUSES),
            )
        )

    def create(
        self,
        session: Session,
        conversation_id: str,
        operation_id: str,
        snapshot: dict,
        status: str = DEFAULT_RUN_STATUS,
    ) -> RunRecord:
        values = dict(snapshot)
        composition_json = values.pop("composition_json", None)
        run = RunRecord(
            conversation_id=conversation_id,
            operation_id=operation_id,
            status=status,
            **values,
        )
        session.add(run)
        session.flush()
        run._composition_json = composition_json
        if composition_json is not None and self.has_composition_column(session, "runs"):
            session.execute(
                text("UPDATE runs SET composition_json = :value WHERE id = :run_id"),
                {
                    "value": json.dumps(composition_json, ensure_ascii=False, sort_keys=True),
                    "run_id": run.id,
                },
            )
        return run

    @staticmethod
    def has_composition_column(session: Session, table: str) -> bool:
        return "composition_json" in {item["name"] for item in inspect(session.connection()).get_columns(table)}

    def attach_compositions(self, session: Session, runs: Iterable[RunRecord]) -> list[RunRecord]:
        items = list(runs)
        if not items or not self.has_composition_column(session, "runs"):
            for run in items:
                if not hasattr(run, "_composition_json"):
                    run._composition_json = None
            return items
        rows = session.execute(
            text("SELECT id, composition_json FROM runs WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
            {"ids": [run.id for run in items]},
        ).all()
        values = {run_id: self._decode_composition(value) for run_id, value in rows}
        for run in items:
            run._composition_json = values.get(run.id)
        return items

    @staticmethod
    def _decode_composition(value) -> dict | None:
        if value is None:
            return None
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                # 非 NULL 的损坏值保留为非空哨兵，交给投影失败关闭而不是回退 legacy。
                return {}
        return value if isinstance(value, dict) else {}

    def has_active_for_workspace(self, session: Session, workspace_id: str) -> bool:
        run = session.scalar(
            select(RunRecord)
            .join(ConversationRecord, ConversationRecord.id == RunRecord.conversation_id)
            .where(
                ConversationRecord.workspace_id == workspace_id,
                RunRecord.status.in_(ACTIVE_STATUSES),
            )
        )
        return run is not None

    def has_active_for_expert(self, session: Session, expert_id: str) -> bool:
        direct = session.scalar(
            select(RunRecord.id)
            .join(ConversationRecord, ConversationRecord.id == RunRecord.conversation_id)
            .where(
                ConversationRecord.expert_owner_id == expert_id,
                RunRecord.status.in_(ACTIVE_STATUSES),
            )
            .limit(1)
        )
        if direct is not None:
            return True
        direct_attempt = session.scalar(
            select(RunAttemptRecord.id)
            .join(
                ExecutionSnapshotRecord,
                ExecutionSnapshotRecord.id == RunAttemptRecord.execution_snapshot_id,
            )
            .where(
                ExecutionSnapshotRecord.scope_kind == "expert",
                ExecutionSnapshotRecord.scope_id == expert_id,
                RunAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
            )
            .limit(1)
        )
        if direct_attempt is not None:
            return True
        # WorkspaceExpert Run 的当前执行事实只在 Attempt/Snapshot 中；必须经实例
        # 回指 Expert，不能只看 Conversation 的直属 owner。
        workspace_expert = session.scalar(
            select(RunRecord.id)
            .join(RunAttemptRecord, RunAttemptRecord.run_id == RunRecord.id)
            .join(
                ExecutionSnapshotRecord,
                ExecutionSnapshotRecord.id == RunAttemptRecord.execution_snapshot_id,
            )
            .join(
                WorkspaceExpertRecord,
                WorkspaceExpertRecord.id == ExecutionSnapshotRecord.scope_id,
            )
            .where(
                ExecutionSnapshotRecord.scope_kind == "workspace_expert",
                WorkspaceExpertRecord.expert_id == expert_id,
                RunAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
            )
            .limit(1)
        )
        if workspace_expert is not None:
            return True
        active_invocation = session.scalar(
            select(AgentInvocationRecord.id)
            .join(WorkspaceExpertRecord, WorkspaceExpertRecord.id == AgentInvocationRecord.workspace_expert_id)
            .where(
                WorkspaceExpertRecord.expert_id == expert_id,
                AgentInvocationRecord.status.in_(ACTIVE_INVOCATION_STATUSES),
            )
            .limit(1)
        )
        return active_invocation is not None

    def runtime_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        rows = session.execute(
            select(ConversationRecord.workspace_id, ConversationRecord.expert_owner_id)
            .join(RunRecord, RunRecord.conversation_id == ConversationRecord.id)
            .where(RunRecord.provider_id == provider_id)
            .distinct()
        )
        runtime_ids: set[str] = set()
        workspace_ids: set[str] = set()
        for workspace_id, expert_owner_id in rows:
            if expert_owner_id is not None:
                runtime_ids.add(expert_owner_id)
            elif workspace_id is not None:
                workspace_ids.add(workspace_id)
        if workspace_ids:
            runtime_ids.update(
                session.scalars(
                    select(WorkspaceRuntimeConfigRecord.runtime_id).where(
                        WorkspaceRuntimeConfigRecord.workspace_id.in_(workspace_ids)
                    )
                )
            )
        return runtime_ids

    def reference_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return set(session.scalars(select(RunRecord.id).where(RunRecord.provider_id == provider_id)))

    def active_run_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return set(
            session.scalars(
                select(RunRecord.id).where(
                    RunRecord.provider_id == provider_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
            )
        )

    def active_runtime_ids(self, session: Session, runtime_ids: set[str] | None = None) -> set[str]:
        """返回仍有活动 Run 的运行身份 ID；不读取旧 Conversation 所有权列。"""
        rows = session.execute(
            select(ConversationRecord.workspace_id, ConversationRecord.expert_owner_id)
            .join(RunRecord, RunRecord.conversation_id == ConversationRecord.id)
            .where(RunRecord.status.in_(ACTIVE_STATUSES))
        )
        active: set[str] = set()
        workspace_ids: set[str] = set()
        for workspace_id, expert_owner_id in rows:
            if expert_owner_id is not None:
                active.add(expert_owner_id)
            elif workspace_id is not None:
                workspace_ids.add(workspace_id)
        if workspace_ids:
            active.update(
                session.scalars(
                    select(WorkspaceRuntimeConfigRecord.runtime_id).where(
                        WorkspaceRuntimeConfigRecord.workspace_id.in_(workspace_ids)
                    )
                )
            )
        if runtime_ids is None:
            return active
        return active & runtime_ids

    def attach_conversation_statuses(
        self,
        session: Session,
        conversations: list[ConversationRecord],
    ) -> list[ConversationRecord]:
        """一次批量查询为整页 Conversation 附加真实 Run 投影与待处理审批类型。"""
        if not conversations:
            return conversations
        conversation_ids = [conversation.id for conversation in conversations]
        # 相关子查询与 Run 状态同属一条语句，保持列表接口的批量查询预算不变。
        pending_kind = (
            select(ApprovalRecord.kind)
            .where(
                ApprovalRecord.conversation_id == RunRecord.conversation_id,
                ApprovalRecord.status == "pending",
            )
            .order_by(desc(ApprovalRecord.created_at))
            .limit(1)
            .scalar_subquery()
        )
        rows = session.execute(
            select(RunRecord.conversation_id, RunRecord.status, pending_kind.label("pending_approval_kind"))
            .where(RunRecord.conversation_id.in_(conversation_ids))
            .order_by(
                RunRecord.conversation_id,
                desc(RunRecord.created_at),
                desc(RunRecord.id),
            )
        )
        grouped: dict[str, list[str]] = {conversation_id: [] for conversation_id in conversation_ids}
        kinds: dict[str, str] = {}
        for conversation_id, status, kind in rows:
            grouped[conversation_id].append(status)
            if kind is not None:
                kinds.setdefault(conversation_id, kind)
        for conversation in conversations:
            projection = project_conversation_run_status(grouped[conversation.id])
            conversation._active_run_status = projection.active_run_status
            conversation._latest_run_status = projection.latest_run_status
            # 只有真正停在等待审批时才暴露类型，避免残留 pending 记录误导调用方。
            conversation._pending_approval_kind = (
                kinds.get(conversation.id) if projection.active_run_status == "waiting_for_approval" else None
            )
        return conversations

    def list_for_conversation(self, session: Session, conversation_id: str) -> list[RunRecord]:
        return list(
            session.scalars(
                select(RunRecord)
                .where(RunRecord.conversation_id == conversation_id)
                .order_by(desc(RunRecord.created_at), desc(RunRecord.id))
            )
        )

    def transition(
        self,
        session: Session,
        run_id: str,
        expected: str | tuple[str, ...] | list[str] | set[str],
        target: str,
        error: str | None = None,
        *,
        expected_attempt_id: str | None = None,
    ) -> RunRecord:
        """以 expected 为比较条件原子推进状态，非法迁移或终态覆盖抛 Conflict。"""
        if target not in RUN_STATUSES:
            raise ValueError(f"未知 Run 状态: {target}")
        expected_statuses = {expected} if isinstance(expected, str) else set(expected)
        allowed_sources = run_transition_sources(target) & expected_statuses
        run = session.get(RunRecord, run_id)
        if run is None:
            raise WorkbenchError("run_not_found", "Run 不存在", 404)
        if expected_attempt_id is not None:
            current_attempt = session.scalar(
                select(RunAttemptRecord.id)
                .where(
                    RunAttemptRecord.run_id == run_id,
                    RunAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
                )
                .limit(1)
            )
            if current_attempt != expected_attempt_id:
                raise ConflictError("execution_identity_stale", "写入不属于当前活动 Attempt")
        if run.status == target:
            # 重复取消/重复终态回调是幂等 no-op，不制造第二个终态事件。
            return run
        statement = update(RunRecord).where(RunRecord.id == run_id, RunRecord.status.in_(allowed_sources))
        if expected_attempt_id is not None:
            statement = statement.where(
                exists().where(
                    RunAttemptRecord.id == expected_attempt_id,
                    RunAttemptRecord.run_id == run_id,
                    RunAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
                )
            )
        updated = session.execute(
            statement.values(status=target, error=error, updated_at=iso_now()).execution_options(
                synchronize_session=False
            )
        )
        if updated.rowcount == 1:
            session.refresh(run)
            return run
        session.refresh(run)
        if run.status == target:
            return run
        current = run.status
        raise ConflictError(
            "run_status_conflict",
            f"Run 状态不能从 {current} 迁移到 {target}",
        )

    def record_usage(
        self,
        session: Session,
        run_id: str,
        usage: dict,
        call_id: str | None = None,
    ) -> RunRecord:
        """把真实 usage 桶累加到 Run；无 usage 时保持 NULL，不用 0 冒充未知。"""
        run = session.get(RunRecord, run_id)
        if run is None:
            raise WorkbenchError("run_not_found", "Run 不存在", 404)
        current = dict(run.usage or {})
        call_ids = list(current.get("call_ids") or [])
        if call_id:
            if call_id in call_ids:
                return run
            call_ids.append(call_id)
        for key in (
            "input_tokens",
            "uncached_input_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "output_tokens",
            "reasoning_tokens",
            "total_tokens",
        ):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                current[key] = int(current.get(key, 0)) + value
        current["calls"] = int(current.get("calls", 0)) + 1
        if call_ids:
            current["call_ids"] = call_ids[-128:]
        run.usage = current
        run.updated_at = iso_now()
        return run

    def interrupt_active(self, session: Session) -> list[RunRecord]:
        now = iso_now()
        runs = list(session.scalars(select(RunRecord).where(RunRecord.status.in_(ACTIVE_STATUSES))))
        for run in runs:
            if "interrupted" not in RUN_TRANSITIONS[run.status]:
                raise ConflictError(
                    "run_status_conflict",
                    f"Run 状态不能从 {run.status} 迁移到 interrupted",
                )
            run.status = "interrupted"
            run.error = "后端重启，运行已中断"
            run.updated_at = now
        return runs


class EventRepository:
    """Run 事件序号与持久事件同事务分配；事务由调用方持有。"""

    @staticmethod
    def _execution_has_exited(session: Session, execution_id: str) -> bool:
        return (
            session.scalar(
                select(RunEventRecord.seq)
                .where(
                    RunEventRecord.type == "execution.exited",
                    RunEventRecord.payload["execution_id"].as_string() == execution_id,
                )
                .limit(1)
            )
            is not None
        )

    def append(
        self,
        session: Session,
        run_id: str,
        event_type: str,
        payload: dict,
        durable: bool = True,
        *,
        attempt_id: str | None = None,
    ) -> tuple[int, str, str]:
        row = session.execute(
            update(RunRecord)
            .where(RunRecord.id == run_id)
            .values(seq=RunRecord.seq + 1, updated_at=iso_now())
            .returning(RunRecord.seq, RunRecord.conversation_id, RunRecord.operation_id)
        ).one_or_none()
        if row is None:
            raise WorkbenchError("run_not_found", "Run 不存在", 404)
        seq, conversation_id, operation_id = row
        execution_id = payload.get("execution_id") if isinstance(payload, dict) else None
        if event_type.startswith("execution.") and execution_id and self._execution_has_exited(session, execution_id):
            raise ConflictError("execution_already_exited", "该 Execution 已退出，拒绝迟到写入")
        # 上面的 UPDATE 已取得 SQLite 写锁。占用事实和序号一起提交或回滚；
        # 即使 Host 在启动后崩溃，也不自动重放可能存在副作用的执行。
        if event_type == "tool.started" and "execution_id" in payload:
            if not durable:
                raise ValueError("执行启动必须持久化")
            claimed = session.scalar(
                select(RunEventRecord.seq)
                .where(
                    RunEventRecord.type == "tool.started",
                    RunEventRecord.payload["execution_id"].as_string() == payload["execution_id"],
                )
                .limit(1)
            )
            if claimed is not None:
                raise ConflictError("execution_already_started", "该 Execution 已登记，禁止重复启动")
        if durable:
            if event_type == "approval.required" and attempt_id and payload.get("approval_id"):
                approval = session.scalar(
                    select(ApprovalRecord).where(
                        ApprovalRecord.run_id == run_id,
                        ApprovalRecord.attempt_id == attempt_id,
                        ApprovalRecord.interrupt_id == payload["approval_id"],
                        ApprovalRecord.status == "pending",
                        ApprovalRecord.action_hash == payload.get("action_hash"),
                    )
                )
                if approval and approval.checkpoint and "seq" not in approval.checkpoint:
                    approval.checkpoint = {**approval.checkpoint, "seq": seq}
            stored_payload = dict(payload)
            if attempt_id is not None:
                stored_payload["attempt_id"] = attempt_id
            session.add(
                RunEventRecord(
                    run_id=run_id,
                    seq=seq,
                    attempt_id=attempt_id,
                    conversation_id=conversation_id,
                    operation_id=operation_id,
                    type=event_type,
                    payload=stored_payload,
                )
            )
            session.flush()
        return seq, conversation_id, operation_id

    def unknown_side_effect_facts(
        self,
        session: Session,
        run_id: str,
        attempt_id: str | None = None,
        *,
        exclude_calls: frozenset[str] = frozenset(),
    ) -> tuple[list[str], bool]:
        """从持久事件判定未结算工具与运行时显式未知副作用。

        只读取 fact 行，不依赖进程内 pending_tool_calls；新 Attempt 不会因旧
        Attempt 的事件被重新标记。
        """
        rows = session.execute(
            select(
                RunEventRecord.seq,
                RunEventRecord.type,
                RunEventRecord.payload,
            )
            .where(
                RunEventRecord.run_id == run_id,
                RunEventRecord.attempt_id == attempt_id if attempt_id is not None else True,
                RunEventRecord.type.in_(
                    (
                        "tool.started",
                        "tool.completed",
                        "tool.failed",
                        "tool.cancelled",
                        "invocation.tool.started",
                        "invocation.tool.completed",
                        "invocation.tool.failed",
                        "invocation.tool.cancelled",
                        "invocation.failed",
                        "invocation.cancelled",
                        "invocation.timed_out",
                        "run.interrupted",
                        "run.unknown_side_effects_settled",
                    )
                ),
            )
            .order_by(RunEventRecord.seq)
        )
        open_calls: set[tuple[str | None, str]] = set()
        flagged = False
        for seq, event_type, payload in rows:
            data = payload if isinstance(payload, dict) else {}
            if event_type == "run.unknown_side_effects_settled":
                open_calls.clear()
                flagged = False
                continue
            child = event_type.startswith("invocation.")
            if (
                not child
                and exclude_calls
                and (event_type == "run.interrupted" or data.get("tool_call_id") in exclude_calls)
            ):
                # 逐项结算后仅复核其余调用，Run 自身的汇总事件不能反过来覆盖明细。
                continue
            if tool_result_unknown(data):
                flagged = True
            call_id = str(data.get("tool_call_id") or data.get("call_id") or f"seq:{seq}")
            key = (str(data.get("invocation_id")) if child else None, call_id)
            event_type = event_type.removeprefix("invocation.")
            if event_type == "tool.started":
                open_calls.add(key)
            elif event_type in ("tool.completed", "tool.failed", "tool.cancelled"):
                open_calls.discard(key)
        return sorted(f"{inv}:{call}" if inv else call for inv, call in open_calls), flagged

    def durable(self, session: Session, run_id: str, after: int) -> list[RunEventRecord]:
        query = (
            select(RunEventRecord)
            .where(RunEventRecord.run_id == run_id, RunEventRecord.seq > after)
            .order_by(RunEventRecord.seq)
        )
        columns = {column["name"] for column in inspect(session.get_bind()).get_columns("run_events")}
        if "attempt_id" in columns:
            query = query.options(undefer(RunEventRecord.attempt_id))
        return list(session.scalars(query))
