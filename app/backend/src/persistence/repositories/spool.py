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


def _mapped_home(
    data_dir: Path,
    run: RunRecord,
    owner: ConversationRecord,
    snapshot: ExecutionSnapshotRecord,
) -> Path:
    """只从历史 Snapshot 与当前 Conversation/Run/Attempt owner 确定受管 Home。"""
    if (
        owner is None
        or (owner.workspace_id is None) == (owner.expert_owner_id is None)
        or snapshot.run_id != run.id
        or snapshot.runtime_id != run.runtime_id
        or snapshot.scope_kind != run.scope_kind
        or snapshot.scope_id != run.scope_id
        or snapshot.workspace_id != run.workspace_id
    ):
        raise ValueError("执行快照不符")
    # Expert 的来源 Workspace 不是 owner；WorkspaceExpert 则必须属于该 Workspace。
    if snapshot.scope_kind == "expert" and snapshot.scope_id == owner.expert_owner_id:
        return expert_runtime_home(data_dir, snapshot.scope_id)
    if owner.workspace_id and owner.workspace_id == snapshot.workspace_id == run.workspace_id:
        if snapshot.scope_kind == "workspace" and snapshot.scope_id == owner.workspace_id:
            return workspace_runtime_home(data_dir, owner.workspace_id)
        if snapshot.scope_kind == "workspace_expert":
            return workspace_expert_runtime_home(data_dir, owner.workspace_id, snapshot.scope_id)
        raise ValueError("Workspace 执行身份不符")
    raise ValueError("执行身份不符")


def _snapshot_home(
    data_dir: Path,
    run: RunRecord,
    owner: ConversationRecord,
    snapshot: ExecutionSnapshotRecord,
) -> Path:
    home = _mapped_home(data_dir, run, owner, snapshot)
    if snapshot.runtime_home != str(home):
        raise ValueError("运行根不符")
    return home


def _authorized_spool_root(
    session: Session,
    data_dir: Path,
    run: RunRecord,
    owner: ConversationRecord,
    snapshot: ExecutionSnapshotRecord,
) -> Path:
    home = _snapshot_home(data_dir, run, owner, snapshot)
    identity = resolve_runtime_identity(
        session,
        snapshot.runtime_id,
        scope_kind=snapshot.scope_kind,
        scope_id=snapshot.scope_id,
        workspace_id=run.workspace_id,
    )
    if identity.agent_home != str(home):
        raise ValueError("运行根不符")
    return home / "execution_spool"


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
    return _authorized_spool_root(session, data_dir, run, owner, snapshot)


def authorized_change_set_patch_root(
    session: Session,
    data_dir: Path,
    item: ArtifactRecord,
    conversation_id: str | None,
) -> Path:
    check_execution_ids(conversation_id, item.attempt_id, item.execution_id, item.tool_call_id)
    if (
        item.root_kind != "change_set_patch"
        or item.relative_path != ""
        or not item.content_hash
        or len(item.content_hash) != 64
        or item.size < 0
        or not isinstance(item.change_set_metadata, dict)
        or item.change_set_metadata.get("patch_sha256") != item.content_hash
        or item.change_set_metadata.get("patch_size") != item.size
    ):
        raise ValueError("无效的 ChangeSet Artifact")
    metadata = item.change_set_metadata
    if (
        metadata.get("run_id") != item.run_id
        or metadata.get("attempt_id") != item.attempt_id
        or metadata.get("execution_id") != item.execution_id
        or metadata.get("tool_call_id") != item.tool_call_id
    ):
        raise ValueError("ChangeSet 关联不符")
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
    attempt = session.get(RunAttemptRecord, item.attempt_id)
    if attempt is None or attempt.run_id != run.id:
        raise ValueError("Attempt 归属不符")
    snapshot = session.get(ExecutionSnapshotRecord, attempt.execution_snapshot_id)
    if snapshot is None:
        raise ValueError("执行快照不存在")
    return _snapshot_home(data_dir, run, owner, snapshot) / "change_set_patch"


def authorized_spool_root_for_attempt(
    session: Session,
    data_dir: Path,
    run_id: str,
    attempt_id: str,
    conversation_id: str,
) -> Path:
    """删除专用：按 Run/Attempt 和会话 owner 解析受管根，不要求已发布 Artifact。"""
    run = session.get(RunRecord, run_id)
    if run is None or run.conversation_id != conversation_id:
        raise ValueError("Run 归属不符")
    owner = session.get(ConversationRecord, conversation_id)
    attempt = session.get(RunAttemptRecord, attempt_id)
    if attempt is None or attempt.run_id != run.id:
        raise ValueError("Attempt 归属不符")
    snapshot = session.get(ExecutionSnapshotRecord, attempt.execution_snapshot_id)
    if snapshot is None:
        raise ValueError("执行快照不存在")
    if snapshot.runtime_home:
        home = _snapshot_home(data_dir, run, owner, snapshot)
    else:
        # 旧回填根只允许按确定性 owner/scope 映射清理；登记输出会在枚举时失败关闭。
        home = _mapped_home(data_dir, run, owner, snapshot)
    return home / "execution_spool"


def _has_execution_spool_artifact(session: Session, attempt_id: str) -> bool:
    return (
        session.scalar(
            select(ArtifactRecord.id)
            .where(
                ArtifactRecord.attempt_id == attempt_id,
                ArtifactRecord.root_kind == "execution_spool",
            )
            .limit(1)
        )
        is not None
    )


def authorized_spool_roots_for_conversation(
    session: Session,
    data_dir: Path,
    conversation_id: str,
) -> list[tuple[Path, str]]:
    run_ids = list(session.scalars(select(RunRecord.id).where(RunRecord.conversation_id == conversation_id)))
    if not run_ids:
        return []
    attempts = session.execute(
        select(
            RunAttemptRecord.id,
            RunAttemptRecord.run_id,
            ExecutionSnapshotRecord.runtime_home,
        )
        .join(ExecutionSnapshotRecord, ExecutionSnapshotRecord.id == RunAttemptRecord.execution_snapshot_id)
        .where(RunAttemptRecord.run_id.in_(run_ids))
    ).all()
    targets: list[tuple[Path, str]] = []
    for attempt_id, run_id, runtime_home in attempts:
        # 旧 Run 回填的 Attempt 没有真实运行根；只有证明没有登记受管输出时
        # 才允许按确定性映射尝试清理孤儿文件。
        if not runtime_home and _has_execution_spool_artifact(session, attempt_id):
            raise ValueError("受管输出缺少运行根")
        targets.append(
            (authorized_spool_root_for_attempt(session, data_dir, run_id, attempt_id, conversation_id), attempt_id)
        )
    return targets


def authorized_spool_roots_for_workspace(
    session: Session,
    data_dir: Path,
    workspace_id: str,
) -> list[tuple[Path, str]]:
    conversation_ids = list(
        session.scalars(select(ConversationRecord.id).where(ConversationRecord.workspace_id == workspace_id))
    )
    targets: list[tuple[Path, str]] = []
    for conversation_id in conversation_ids:
        targets.extend(authorized_spool_roots_for_conversation(session, data_dir, conversation_id))
    return targets
