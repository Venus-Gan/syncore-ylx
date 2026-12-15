from __future__ import annotations

import re

from sqlalchemy import desc, insert, inspect, select
from sqlalchemy.orm import Session, undefer

from db_models import ArtifactRecord, ConversationRecord, RunRecord
from domain.execution import ExecutionRequest, ProcessResult
from errors import WorkbenchError


class ArtifactRepository:
    """Artifact 元数据的持久化细节；事务由调用方持有。"""

    def save(
        self,
        session: Session,
        run: RunRecord,
        runtime_id: str,
        name: str,
        relative_path: str,
        content_type: str,
        size: int,
        *,
        root_kind: str = "agent_home",
        content_hash: str | None = None,
    ) -> ArtifactRecord:
        # runtime_id 是当前调用方的运行身份参数；Artifact 所有权由会话继承，
        # 不从该值反推，保留参数以维持既有调用 seam。
        del runtime_id
        if root_kind in {"execution_spool", "change_set_patch"}:
            raise ValueError("受管输出必须通过专用 Artifact 写入")
        workspace_id, expert_owner_id = self._owner(session, run)
        # 普通产物只写公共列；ORM flush 会在历史库上隐式写入不存在的可空扩展列。
        statement = insert(ArtifactRecord).values(
            workspace_id=workspace_id,
            expert_owner_id=expert_owner_id,
            run_id=run.id,
            name=name,
            root_kind=root_kind,
            relative_path=relative_path,
            content_type=content_type,
            size=size,
            content_hash=content_hash,
        )
        return session.scalars(statement.returning(ArtifactRecord)).one()

    @staticmethod
    def _owner(session: Session, run: RunRecord) -> tuple[str | None, str | None]:
        conversation = session.get(ConversationRecord, run.conversation_id)
        if conversation is None:
            raise WorkbenchError("conversation_not_found", "Artifact 所属 Conversation 不存在", 404)
        workspace_id = conversation.workspace_id
        expert_owner_id = conversation.expert_owner_id
        if (workspace_id is None) == (expert_owner_id is None):
            raise WorkbenchError("conversation_owner_invalid", "Artifact 所属会话没有唯一所有权", 500)
        return workspace_id, expert_owner_id

    def save_execution_spools(
        self, session: Session, run: RunRecord, request: ExecutionRequest, result: ProcessResult
    ) -> None:
        workspace_id, expert_owner_id = self._owner(session, run)
        for stream, meta in (("stdout", result.stdout_spool), ("stderr", result.stderr_spool)):
            if meta is None or meta.artifact_id is None:
                continue
            if stream != meta.stream or not meta.stored_bytes or not re.fullmatch(r"[0-9a-f]{32}", meta.artifact_id):
                raise ValueError("无效的执行输出关联")
            session.add(
                ArtifactRecord(
                    id=meta.artifact_id,
                    workspace_id=workspace_id,
                    expert_owner_id=expert_owner_id,
                    run_id=run.id,
                    attempt_id=request.attempt_id,
                    execution_id=request.execution_id,
                    tool_call_id=request.tool_call_id,
                    stream=stream,
                    name=f"{stream}.bin",
                    root_kind="execution_spool",
                    relative_path="",
                    content_type="application/octet-stream",
                    size=meta.stored_bytes,
                    content_hash=meta.sha256,
                    observed_bytes=meta.observed_bytes,
                    artifact_truncated=meta.artifact_truncated,
                )
            )
        session.flush()

    def save_change_set_patch(
        self,
        session: Session,
        run: RunRecord,
        *,
        artifact_id: str,
        attempt_id: str,
        execution_id: str,
        tool_call_id: str,
        size: int,
        content_hash: str,
        metadata: dict,
    ) -> ArtifactRecord:
        existing = session.scalar(
            select(ArtifactRecord).where(
                ArtifactRecord.run_id == run.id,
                ArtifactRecord.attempt_id == attempt_id,
                ArtifactRecord.root_kind == "change_set_patch",
            )
        )
        if existing is not None:
            return existing
        workspace_id, expert_owner_id = self._owner(session, run)
        statement = insert(ArtifactRecord).values(
            id=artifact_id,
            workspace_id=workspace_id,
            expert_owner_id=expert_owner_id,
            run_id=run.id,
            attempt_id=attempt_id,
            execution_id=execution_id,
            tool_call_id=tool_call_id,
            name="change_set.patch",
            root_kind="change_set_patch",
            relative_path="",
            content_type="text/x-diff",
            size=size,
            content_hash=content_hash,
            change_set_metadata=metadata,
        )
        return session.scalars(statement.returning(ArtifactRecord)).one()

    def list_for_owner(
        self,
        session: Session,
        *,
        workspace_id: str | None,
        expert_owner_id: str | None,
    ) -> list[ArtifactRecord]:
        if (workspace_id is None) == (expert_owner_id is None):
            return []
        query = select(ArtifactRecord)
        columns = {column["name"] for column in inspect(session.get_bind()).get_columns("artifacts")}
        if "attempt_id" in columns:
            query = query.options(undefer(ArtifactRecord.attempt_id))
        if "execution_id" in columns:
            query = query.options(
                undefer(ArtifactRecord.execution_id),
                undefer(ArtifactRecord.tool_call_id),
                undefer(ArtifactRecord.stream),
                undefer(ArtifactRecord.observed_bytes),
                undefer(ArtifactRecord.artifact_truncated),
            )
        if workspace_id is not None:
            query = query.where(ArtifactRecord.workspace_id == workspace_id)
        else:
            query = query.where(ArtifactRecord.expert_owner_id == expert_owner_id)
        return list(session.scalars(query.order_by(desc(ArtifactRecord.created_at))))
