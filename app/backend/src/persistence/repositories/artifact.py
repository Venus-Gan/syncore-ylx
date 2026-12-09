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
        profile_id: str,
        name: str,
        relative_path: str,
        content_type: str,
        size: int,
        *,
        root_kind: str = "agent_home",
        content_hash: str | None = None,
    ) -> ArtifactRecord:
        conversation = session.get(ConversationRecord, run.conversation_id)
        if conversation is None:
            raise WorkbenchError("conversation_not_found", "Artifact 所属 Conversation 不存在", 404)
        workspace_id = conversation.workspace_id
        expert_owner_id = conversation.expert_owner_id
        if (workspace_id is None) == (expert_owner_id is None):
            raise WorkbenchError("conversation_owner_invalid", "Artifact 所属会话没有唯一所有权", 500)
        artifact = ArtifactRecord(
            # profile_id 仍是 07 前的旧 DTO/迁移校验列；新所有权由会话继承。
            profile_id=conversation.profile_id,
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

    def list_for_profile(self, session: Session, profile_id: str) -> list[ArtifactRecord]:
        return list(
            session.scalars(
                select(ArtifactRecord)
                .where(ArtifactRecord.profile_id == profile_id)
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
