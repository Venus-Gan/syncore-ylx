from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from sqlalchemy import bindparam, desc, inspect, select, text, update
from sqlalchemy.orm import Session

from db_models import (
    AgentInvocationRecord,
    ExecutionSnapshotRecord,
    RunAttemptRecord,
    RunEventRecord,
    RunRecord,
    iso_now,
)
from domain.run_attempts import (
    ACTIVE_ATTEMPT_STATUSES,
    ACTIVE_INVOCATION_STATUSES,
    TERMINAL_ATTEMPT_STATUSES,
    TERMINAL_INVOCATION_STATUSES,
    checked_attempt_status,
    run_status_to_attempt_status,
)
from domain.toolchain import ToolchainGrant
from errors import ConflictError

SNAPSHOT_FIELDS = (
    "scope_kind",
    "scope_id",
    "workspace_id",
    "runtime_id",
    "provider_id",
    "model",
    "thinking",
    "reasoning_level",
    "runtime_revision",
    "config_hash",
    "system_prompt",
    "prompt_hash",
    "policy_hash",
    "policy",
    "resolved_capabilities",
    "working_root",
    "runtime_home",
    "memory_namespace",
    "a2ui_enabled",
    "composition_json",
    "toolchain",
    "toolchain_manifest_hash",
)


def workspace_expert_has_active_execution(session: Session, workspace_expert_id: str) -> bool:
    """同一实例的活动 Attempt 或 Invocation 都是可持久检查的占用事实。"""
    active_attempt = session.scalar(
        select(RunAttemptRecord.id)
        .join(
            ExecutionSnapshotRecord,
            ExecutionSnapshotRecord.id == RunAttemptRecord.execution_snapshot_id,
        )
        .where(
            ExecutionSnapshotRecord.scope_kind == "workspace_expert",
            ExecutionSnapshotRecord.scope_id == workspace_expert_id,
            RunAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
        )
        .limit(1)
    )
    if active_attempt is not None:
        return True
    active_invocation = session.scalar(
        select(AgentInvocationRecord.id)
        .where(
            AgentInvocationRecord.workspace_expert_id == workspace_expert_id,
            AgentInvocationRecord.status.in_(ACTIVE_INVOCATION_STATUSES),
        )
        .limit(1)
    )
    return active_invocation is not None


class AttemptRepository:
    """RunAttempt、ExecutionSnapshot 与 Invocation 的持久化细节。"""

    def create_initial(self, session: Session, run: RunRecord, snapshot: dict[str, Any]) -> RunAttemptRecord:
        if self.for_run(session, run.id):
            raise ValueError("Run 已有 Attempt，不能重复创建初始 Attempt")
        snapshot_record = self._create_snapshot(session, run.id, snapshot)
        attempt = RunAttemptRecord(
            run_id=run.id,
            execution_snapshot_id=snapshot_record.id,
            attempt_no=1,
            status="pending",
            created_at=run.created_at,
            updated_at=run.created_at,
        )
        session.add(attempt)
        session.flush()
        return attempt

    def ensure_for_run(self, session: Session, run: RunRecord) -> RunAttemptRecord:
        """旧 Run 或直接构造记录缺少 Attempt 时，按现有 Run 列做一次兼容回填。"""
        existing = self.latest(session, run.id)
        if existing is not None:
            return existing
        return self.create_initial(session, run, self.snapshot_from_run(run))

    def _create_snapshot(self, session: Session, run_id: str, values: dict[str, Any]) -> ExecutionSnapshotRecord:
        data = {field: values.get(field) for field in SNAPSHOT_FIELDS}
        record = ExecutionSnapshotRecord(
            run_id=run_id,
            scope_kind=str(data.get("scope_kind") or "workspace"),
            scope_id=str(data.get("scope_id") or ""),
            workspace_id=data.get("workspace_id"),
            runtime_id=str(data.get("runtime_id") or ""),
            provider_id=data.get("provider_id"),
            model=str(data.get("model") or ""),
            thinking=data.get("thinking"),
            reasoning_level=data.get("reasoning_level"),
            runtime_revision=int(data.get("runtime_revision") or 1),
            config_hash=str(data.get("config_hash") or ""),
            system_prompt=str(data.get("system_prompt") or ""),
            prompt_hash=str(data.get("prompt_hash") or ""),
            policy_hash=str(data.get("policy_hash") or ""),
            policy=dict(data.get("policy") or {}),
            resolved_capabilities=dict(data.get("resolved_capabilities") or {}),
            working_root=str(data.get("working_root") or ""),
            runtime_home=str(data.get("runtime_home") or ""),
            memory_namespace=str(data.get("memory_namespace") or ""),
            a2ui_enabled=bool(data.get("a2ui_enabled", True)),
            created_at=iso_now(),
        )
        record.toolchain = dict(data.get("toolchain") or {}) or None
        record.toolchain_manifest_hash = str(data.get("toolchain_manifest_hash") or "")
        composition_json = dict(data["composition_json"]) if data.get("composition_json") else None
        session.add(record)
        session.flush()
        record._composition_json = composition_json
        if composition_json is not None and self._has_composition_column(session):
            session.execute(
                text("UPDATE execution_snapshots SET composition_json = :value WHERE id = :snapshot_id"),
                {
                    "value": json.dumps(composition_json, ensure_ascii=False, sort_keys=True),
                    "snapshot_id": record.id,
                },
            )
        return record

    @staticmethod
    def snapshot_from_run(run: RunRecord) -> dict[str, Any]:
        return {
            "scope_kind": run.scope_kind,
            "scope_id": run.scope_id,
            "workspace_id": run.workspace_id,
            "runtime_id": run.runtime_id,
            "provider_id": run.provider_id,
            "model": run.model,
            "thinking": run.thinking,
            "reasoning_level": run.reasoning_level,
            "runtime_revision": run.runtime_revision,
            "config_hash": run.config_hash,
            "system_prompt": "",
            "prompt_hash": "",
            "policy_hash": "",
            "policy": {},
            "resolved_capabilities": {},
            "working_root": "",
            "runtime_home": "",
            "memory_namespace": "",
            "a2ui_enabled": bool(run.a2ui_enabled),
            "composition_json": getattr(run, "_composition_json", None),
            "toolchain": None,
            "toolchain_manifest_hash": "",
        }

    def create_retry(
        self, session: Session, run: RunRecord, *, refreshed: ToolchainGrant | None = None
    ) -> RunAttemptRecord:
        previous = self.latest(session, run.id)
        if previous is None:
            previous = self.ensure_for_run(session, run)
        previous_snapshot = self.snapshot(session, previous.execution_snapshot_id)
        if previous_snapshot is None:
            raise ValueError("Attempt 缺少 ExecutionSnapshot")
        values = {field: getattr(previous_snapshot, field) for field in SNAPSHOT_FIELDS}
        self._validate_frozen_toolchain(values)
        if refreshed is not None:
            refreshed.verify_integrity()
            if refreshed.manifest_hash != values["toolchain_manifest_hash"]:
                raise ValueError("工具链清单已变化")
            values["toolchain"] = refreshed.to_dict()
        snapshot_record = self._create_snapshot(session, run.id, values)
        attempt = RunAttemptRecord(
            run_id=run.id,
            execution_snapshot_id=snapshot_record.id,
            attempt_no=int(previous.attempt_no) + 1,
            parent_attempt_id=previous.id,
            status="pending",
            created_at=iso_now(),
            updated_at=iso_now(),
        )
        session.add(attempt)
        session.flush()
        return attempt

    @staticmethod
    def _validate_frozen_toolchain(values: dict[str, Any]) -> None:
        raw = values.get("toolchain")
        if not raw:
            if values.get("toolchain_manifest_hash"):
                raise ValueError("Snapshot 声明 toolchain hash 但缺少 grant")
            return
        grant = ToolchainGrant.from_dict(raw)
        if grant.manifest_hash != values.get("toolchain_manifest_hash"):
            raise ValueError("Snapshot ToolchainGrant hash 不一致")

    def latest(self, session: Session, run_id: str) -> RunAttemptRecord | None:
        return session.scalar(
            select(RunAttemptRecord)
            .where(RunAttemptRecord.run_id == run_id)
            .order_by(desc(RunAttemptRecord.attempt_no))
            .limit(1)
        )

    def active(self, session: Session, run_id: str) -> RunAttemptRecord | None:
        return session.scalar(
            select(RunAttemptRecord)
            .where(
                RunAttemptRecord.run_id == run_id,
                RunAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
            )
            .order_by(desc(RunAttemptRecord.attempt_no))
            .limit(1)
        )

    def for_run(self, session: Session, run_id: str) -> list[RunAttemptRecord]:
        return list(
            session.scalars(
                select(RunAttemptRecord).where(RunAttemptRecord.run_id == run_id).order_by(RunAttemptRecord.attempt_no)
            )
        )

    def has_active_execution_for_workspace_expert(self, session: Session, workspace_expert_id: str) -> bool:
        return workspace_expert_has_active_execution(session, workspace_expert_id)

    def snapshot(self, session: Session, snapshot_id: str) -> ExecutionSnapshotRecord | None:
        record = session.get(ExecutionSnapshotRecord, snapshot_id)
        if record is not None:
            self.attach_compositions(session, [record])
        return record

    @staticmethod
    def _has_composition_column(session: Session) -> bool:
        return "composition_json" in {
            item["name"] for item in inspect(session.connection()).get_columns("execution_snapshots")
        }

    def attach_compositions(
        self,
        session: Session,
        snapshots: Iterable[ExecutionSnapshotRecord],
    ) -> list[ExecutionSnapshotRecord]:
        items = list(snapshots)
        if not items:
            return items
        if not self._has_composition_column(session):
            for item in items:
                item._composition_json = None
            return items
        rows = session.execute(
            text("SELECT id, composition_json FROM execution_snapshots WHERE id IN :ids").bindparams(
                bindparam("ids", expanding=True)
            ),
            {"ids": [item.id for item in items]},
        ).all()
        values = {snapshot_id: self._decode_composition(value) for snapshot_id, value in rows}
        for item in items:
            item._composition_json = values.get(item.id)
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

    def snapshot_for_attempt(
        self, session: Session, attempt_id: str
    ) -> tuple[RunAttemptRecord, ExecutionSnapshotRecord]:
        attempt = session.get(RunAttemptRecord, attempt_id)
        if attempt is None:
            raise ValueError("RunAttempt 不存在")
        snapshot = session.get(ExecutionSnapshotRecord, attempt.execution_snapshot_id)
        if snapshot is None:
            raise ValueError("RunAttempt 缺少 ExecutionSnapshot")
        return attempt, snapshot

    def sync_run_status(
        self,
        session: Session,
        run: RunRecord,
        target: str,
        error: str | None = None,
        *,
        unknown_side_effects: bool | None = None,
    ) -> RunAttemptRecord | None:
        attempt_status = run_status_to_attempt_status(target)
        if attempt_status is None:
            return self.active(session, run.id)
        attempt = self.active(session, run.id)
        if attempt is None:
            # 兼容直接创建/旧数据：补齐一次 Attempt 后再同步，不能让事实静默丢失。
            attempt = self.ensure_for_run(session, run)
        if attempt.status in TERMINAL_ATTEMPT_STATUSES and attempt.status != attempt_status:
            return attempt
        now = iso_now()
        attempt.status = checked_attempt_status(attempt_status)
        if attempt.status == "running" and attempt.started_at is None:
            attempt.started_at = now
        if attempt.status in TERMINAL_ATTEMPT_STATUSES:
            attempt.ended_at = now
            attempt.error = error
            attempt.usage = run.usage
            if unknown_side_effects is not None:
                attempt.unknown_side_effects = bool(unknown_side_effects)
        attempt.updated_at = now
        return attempt

    def interrupt_run(
        self,
        session: Session,
        run: RunRecord,
        error: str,
        *,
        unknown_side_effects: bool = False,
    ) -> None:
        self.sync_run_status(
            session,
            run,
            "interrupted",
            error,
            unknown_side_effects=unknown_side_effects,
        )

    def interrupt_active_invocations(self, session: Session) -> set[str]:
        """清理所有残留占用。只有开放子调用才给所属 Attempt 增加未知事实。"""
        rows = session.execute(
            select(AgentInvocationRecord, RunRecord.conversation_id)
            .join(RunRecord, RunRecord.id == AgentInvocationRecord.run_id)
            .where(AgentInvocationRecord.status.in_(ACTIVE_INVOCATION_STATUSES))
        )
        children = set()
        now = iso_now()
        for record, thread in rows:
            child = record.parent_invocation_id is not None or record.invocation_thread_id != thread
            if child:
                children.add(record.attempt_id)
            record.status = "interrupted"
            record.error = "backend_restart: 后端重启，子调用已中断" if child else "backend_restart"
            record.ended_at = record.ended_at or now
            record.updated_at = now
        if children:
            session.execute(
                update(RunAttemptRecord)
                .where(RunAttemptRecord.id.in_(children))
                .values(unknown_side_effects=True, updated_at=now)
            )
        session.flush()
        return children

    @staticmethod
    def schema_available(session: Session) -> bool:
        """0017 pre-contract 验收只读历史，不能假定 0021 已应用。"""
        return inspect(session.get_bind()).has_table("run_attempts")

    def attach(self, session: Session, runs: Iterable[RunRecord]) -> list[RunRecord]:
        items = list(runs)
        if not self.schema_available(session):
            return items
        for run in items:
            attempts = self.for_run(session, run.id)
            for attempt in attempts:
                attempt._snapshot = self.snapshot(session, attempt.execution_snapshot_id)
                settlement = session.scalar(
                    select(RunEventRecord)
                    .where(
                        RunEventRecord.run_id == run.id,
                        RunEventRecord.attempt_id == attempt.id,
                        RunEventRecord.type == "run.unknown_side_effects_settled",
                    )
                    .order_by(desc(RunEventRecord.seq))
                    .limit(1)
                )
                attempt._settlement = dict(settlement.payload) if settlement is not None else None
            active = next(
                (attempt for attempt in reversed(attempts) if attempt.status in ACTIVE_ATTEMPT_STATUSES),
                None,
            )
            run._attempts = attempts
            run._active_attempt_id = active.id if active is not None else None
        return items

    def create_invocation(
        self,
        session: Session,
        *,
        run_id: str,
        attempt_id: str,
        invocation_thread_id: str,
        parent_invocation_id: str | None = None,
        workspace_expert_id: str | None = None,
        status: str = "pending",
        usage: dict | None = None,
        error: str | None = None,
    ) -> AgentInvocationRecord:
        now = iso_now()
        record = AgentInvocationRecord(
            run_id=run_id,
            attempt_id=attempt_id,
            parent_invocation_id=parent_invocation_id,
            workspace_expert_id=workspace_expert_id,
            invocation_thread_id=invocation_thread_id,
            status=status,
            usage=usage,
            error=error,
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.flush()
        return record

    def invocation(self, session: Session, invocation_id: str) -> AgentInvocationRecord | None:
        return session.get(AgentInvocationRecord, invocation_id)

    def invocations_for_run(self, session: Session, run_id: str) -> list[AgentInvocationRecord]:
        return list(
            session.scalars(
                select(AgentInvocationRecord)
                .where(AgentInvocationRecord.run_id == run_id)
                .order_by(AgentInvocationRecord.created_at, AgentInvocationRecord.id)
            )
        )

    def update_invocation(
        self,
        session: Session,
        invocation_id: str,
        *,
        expected_attempt_id: str | None = None,
        status: str | None = None,
        usage: dict | None = None,
        error: str | None = None,
        started: bool = False,
        ended: bool = False,
    ) -> AgentInvocationRecord:
        record = self.invocation(session, invocation_id)
        if record is None:
            raise LookupError(f"AgentInvocation 不存在: {invocation_id}")
        if expected_attempt_id is not None and record.attempt_id != expected_attempt_id:
            raise ConflictError("execution_identity_stale", "AgentInvocation 不属于预期 Attempt")
        active = self.active(session, record.run_id)
        if active is None or active.id != record.attempt_id:
            raise ConflictError("execution_identity_stale", "AgentInvocation 不属于当前活动 Attempt")
        if record.status in TERMINAL_INVOCATION_STATUSES and (
            (status is not None and status != record.status)
            or usage is not None
            or error is not None
            or started
            or ended
        ):
            raise ConflictError("invocation_terminal", "AgentInvocation 已终态，拒绝迟到写入")
        now = iso_now()
        values: dict[str, Any] = {"updated_at": now}
        if status is not None:
            values["status"] = status
        if usage is not None:
            values["usage"] = dict(usage)
        if error is not None:
            values["error"] = error
        if started and record.started_at is None:
            values["started_at"] = now
        if ended and record.ended_at is None:
            values["ended_at"] = now
        result = session.execute(
            update(AgentInvocationRecord)
            .where(
                AgentInvocationRecord.id == invocation_id,
                AgentInvocationRecord.attempt_id == active.id,
                AgentInvocationRecord.status == record.status,
            )
            .values(**values)
        )
        if result.rowcount != 1:
            raise ConflictError("invocation_conflict", "AgentInvocation 状态已变化，拒绝迟到写入")
        session.refresh(record)
        return record
