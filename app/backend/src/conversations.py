from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from db_models import (
    A2UIMessageRecord,
    ApprovalRecord,
    ArtifactRecord,
    ConversationRecord,
    ExpertRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
    WorkspaceRecord,
    iso_now,
)
from domain.execution import ACTIVE_STATUSES
from errors import ConflictError, NotFoundError, ValidationError


class ConversationService:
    """Conversation 标题、删除与级联语义。"""

    def __init__(self, sessions: sessionmaker):
        self.sessions = sessions

    def get(self, conversation_id: str) -> ConversationRecord:
        with self.sessions() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            return conversation

    @staticmethod
    def _require_active(conversation: ConversationRecord) -> None:
        if conversation.archived_at is not None:
            raise ConflictError("conversation_archived", "会话已归档，请先恢复后再操作")

    @staticmethod
    def _owner_archived(session, conversation: ConversationRecord) -> bool:
        if conversation.workspace_id is not None:
            workspace = session.get(WorkspaceRecord, conversation.workspace_id)
            return workspace is None or workspace.archived_at is not None
        if conversation.expert_owner_id is not None:
            expert = session.get(ExpertRecord, conversation.expert_owner_id)
            return expert is None or expert.archived_at is not None
        return True

    def archive(self, conversation_id: str) -> ConversationRecord:
        with self.sessions.begin() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            if self._owner_archived(session, conversation):
                raise ConflictError("workspace_archived", "所属工作区或 Expert 已归档，请先恢复")
            if conversation.archived_at is not None:
                return conversation
            active = session.scalar(
                select(RunRecord).where(
                    RunRecord.conversation_id == conversation_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
            )
            if active is not None:
                raise ConflictError("conversation_busy", "会话还有运行中的任务，请先停止后再归档")
            now = iso_now()
            conversation.archived_at = now
            conversation.updated_at = now
            return conversation

    def unarchive(self, conversation_id: str) -> ConversationRecord:
        with self.sessions.begin() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            if self._owner_archived(session, conversation):
                raise ConflictError("workspace_archived", "请先恢复所属工作区或 Expert，再恢复会话")
            if conversation.archived_at is not None:
                conversation.archived_at = None
                conversation.updated_at = iso_now()
            return conversation

    def rename(self, conversation_id: str, title: str) -> ConversationRecord:
        with self.sessions.begin() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            self._require_active(conversation)
            clean_title = title.strip()
            if not clean_title:
                raise ValidationError("conversation_title_invalid", "会话标题不能为空")
            conversation.title = clean_title
            conversation.title_source = "manual"
            conversation.updated_at = iso_now()
            return conversation

    def update_model(
        self,
        conversation_id: str,
        provider_id: str,
        model: str,
        thinking: bool | None,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ConversationRecord:
        with self.sessions.begin() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            self._require_active(conversation)
            active = session.scalar(
                select(RunRecord).where(
                    RunRecord.conversation_id == conversation_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
            )
            if active is not None:
                raise ConflictError("conversation_busy", "会话仍有活动 Run，不能切换模型")
            model_changed = conversation.provider_id != provider_id or conversation.model != model
            conversation.provider_id = provider_id
            conversation.model = model
            conversation.thinking = thinking
            if reasoning_level_set:
                conversation.reasoning_level = reasoning_level
            elif model_changed:
                # 新模型使用自己的默认档，不能把旧模型的档位串过来。
                conversation.reasoning_level = None
            conversation.updated_at = iso_now()
            return conversation

    def ensure_deletable(self, conversation_id: str) -> None:
        with self.sessions() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            if conversation.archived_at is None:
                raise ConflictError("conversation_not_archived", "会话必须先归档，才能永久删除")
            active = session.scalar(
                select(RunRecord).where(
                    RunRecord.conversation_id == conversation_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
            )
            if active is not None:
                raise ConflictError("conversation_busy", "会话仍有活动 Run，请先停止或等待完成")

    def delete(self, conversation_id: str) -> None:
        self.ensure_deletable(conversation_id)
        with self.sessions.begin() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            run_ids = list(session.scalars(select(RunRecord.id).where(RunRecord.conversation_id == conversation_id)))
            session.query(ApprovalRecord).filter(ApprovalRecord.conversation_id == conversation_id).delete(
                synchronize_session=False
            )
            session.query(RunEventRecord).filter(RunEventRecord.conversation_id == conversation_id).delete(
                synchronize_session=False
            )
            session.query(A2UIMessageRecord).filter(A2UIMessageRecord.conversation_id == conversation_id).delete(
                synchronize_session=False
            )
            session.query(MessageRecord).filter(MessageRecord.conversation_id == conversation_id).delete(
                synchronize_session=False
            )
            if run_ids:
                session.query(ArtifactRecord).filter(ArtifactRecord.run_id.in_(run_ids)).delete(
                    synchronize_session=False
                )
            session.query(RunRecord).filter(RunRecord.conversation_id == conversation_id).delete(
                synchronize_session=False
            )
            session.delete(conversation)
