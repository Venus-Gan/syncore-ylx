from __future__ import annotations

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from db_models import ArtifactRecord, ConversationRecord, RunRecord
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
        # runtime_id 是当前调用方的运行身份参数；旧 Artifact.profile_id 由会话继承，
        # 不从该值反推，保留参数以维持既有调用 seam。
        del runtime_id
        conversation = session.get(ConversationRecord, run.conversation_id)
        if conversation is None:
            raise WorkbenchError("conversation_not_found", "Artifact 所属 Conversation 不存在", 404)
        workspace_id = conversation.workspace_id
        expert_owner_id = conversation.expert_owner_id
        if (workspace_id is None) == (expert_owner_id is None):
            raise WorkbenchError("conversation_owner_invalid", "Artifact 所属会话没有唯一所有权", 500)
        artifact = ArtifactRecord(
            # 保留旧列 profile_id 供迁移校验；新所有权由会话继承。
            legacy_profile_id=conversation.legacy_profile_id,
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
        session.add(artifact)
        session.flush()
        return artifact

    def list_for_legacy_profile(self, session: Session, legacy_profile_id: str) -> list[ArtifactRecord]:
        return list(
            session.scalars(
                select(ArtifactRecord)
                .where(ArtifactRecord.legacy_profile_id == legacy_profile_id)
                .order_by(desc(ArtifactRecord.created_at))
            )
        )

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
        if workspace_id is not None:
            query = query.where(ArtifactRecord.workspace_id == workspace_id)
        else:
            query = query.where(ArtifactRecord.expert_owner_id == expert_owner_id)
        return list(session.scalars(query.order_by(desc(ArtifactRecord.created_at))))
