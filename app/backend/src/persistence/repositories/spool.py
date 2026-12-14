"""按历史 Attempt 和已发布的执行事实授权；不选择或创建当前 Attempt。"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from db_models import (
    ArtifactRecord,
    ConversationRecord,
    ExecutionSnapshotRecord,
    RunAttemptRecord,
    RunEventRecord,
    RunRecord,
)
from domain.execution import SpoolMetadata
from domain.execution_events import check_execution_ids
from persistence.runtime_identity import resolve_runtime_identity
from runtime_homes import expert_runtime_home, workspace_expert_runtime_home, workspace_runtime_home


def _check_publication(session: Session, run: RunRecord, item: ArtifactRecord) -> None:
    # 登记与执行终态分属不同事务。既要有退出事实，也要核对工具终态中发布的同一流。
    event = RunEventRecord
    facts = session.execute(
        select(event.type, event.payload)
        .where(
            event.run_id == run.id,
            event.conversation_id == run.conversation_id,
            event.operation_id == run.operation_id,
            event.attempt_id == item.attempt_id,
            event.type.in_(("execution.exited", "tool.completed", "tool.failed")),
            event.payload["execution_id"].as_string() == item.execution_id,
        )
        .order_by(event.seq)
        .limit(3)
    ).all()
    if len(facts) != 2 or facts[0].type != "execution.exited" or facts[1].type not in ("tool.completed", "tool.failed"):
        raise ValueError("未发布的执行输出")
    for _, payload in facts:
        if (
            payload.get("attempt_id") != item.attempt_id
            or payload.get("tool_call_id") != item.tool_call_id
            or not isinstance(payload.get("artifact_ids"), list)
            or item.id not in payload["artifact_ids"]
        ):
            raise ValueError("执行关联不符")
    meta = SpoolMetadata(
        item.stream, item.observed_bytes, item.size, item.artifact_truncated, item.content_hash, item.id
    )
    streams = facts[1].payload.get("streams")
    if not isinstance(streams, list) or asdict(meta) not in streams:
        raise ValueError("执行流不符")


def authorized_spool_root(session: Session, data_dir: Path, item: ArtifactRecord, conversation_id: str | None) -> Path:
    check_execution_ids(conversation_id, item.attempt_id, item.execution_id, item.tool_call_id)
    if item.root_kind != "execution_spool" or item.relative_path != "" or not item.content_hash or not item.size:
        raise ValueError("无效的受管输出")
    run = session.get(RunRecord, item.run_id)
    if run is None or run.conversation_id != conversation_id:
        raise ValueError("Run 归属不符")
    owner = session.get(ConversationRecord, conversation_id)
    if (
        owner is None
        or (owner.workspace_id is None) == (owner.expert_owner_id is None)
        or (owner.workspace_id, owner.expert_owner_id) != (item.workspace_id, item.expert_owner_id)
    ):
        raise ValueError("会话归属不符")
    snapshot = session.scalar(
        select(ExecutionSnapshotRecord)
        .join(RunAttemptRecord, RunAttemptRecord.execution_snapshot_id == ExecutionSnapshotRecord.id)
        .where(
            RunAttemptRecord.id == item.attempt_id,
            RunAttemptRecord.run_id == run.id,
            ExecutionSnapshotRecord.run_id == run.id,
            ExecutionSnapshotRecord.runtime_id == run.runtime_id,
            ExecutionSnapshotRecord.scope_kind == run.scope_kind,
            ExecutionSnapshotRecord.scope_id == run.scope_id,
        )
    )
    if snapshot is None:
        raise ValueError("执行快照不符")
    _check_publication(session, run, item)
    # Expert 的来源 Workspace 不是 owner；WorkspaceExpert 则必须属于该 Workspace。
    if snapshot.scope_kind == "expert" and snapshot.scope_id == owner.expert_owner_id:
        home = expert_runtime_home(data_dir, snapshot.scope_id)
    elif owner.workspace_id and owner.workspace_id == snapshot.workspace_id == run.workspace_id:
        if snapshot.scope_kind == "workspace" and snapshot.scope_id == owner.workspace_id:
            home = workspace_runtime_home(data_dir, owner.workspace_id)
        elif snapshot.scope_kind == "workspace_expert":
            home = workspace_expert_runtime_home(data_dir, owner.workspace_id, snapshot.scope_id)
        else:
            raise ValueError("Workspace 执行身份不符")
    else:
        raise ValueError("执行身份不符")
    identity = resolve_runtime_identity(
        session,
        snapshot.runtime_id,
        scope_kind=snapshot.scope_kind,
        scope_id=snapshot.scope_id,
        workspace_id=run.workspace_id,
    )
    if snapshot.runtime_home != str(home) or identity.agent_home != str(home):
        raise ValueError("运行根不符")
    return home / "execution_spool"
