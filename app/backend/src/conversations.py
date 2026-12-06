from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from db_models import (
    A2UIMessageRecord,
    ApprovalRecord,
    ArtifactRecord,
    ConversationRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
    iso_now,
)
from errors import ConflictError, NotFoundError, ValidationError
from store import ACTIVE_STATUSES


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

    def rename(self, conversation_id: str, title: str) -> ConversationRecord:
        with self.sessions.begin() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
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
    ) -> ConversationRecord:
        with self.sessions.begin() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            active = session.scalar(
                select(RunRecord).where(
                    RunRecord.conversation_id == conversation_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
            )
            if active is not None:
                raise ConflictError("conversation_busy", "会话仍有活动 Run，不能切换模型")
            conversation.provider_id = provider_id
            conversation.model = model
            conversation.thinking = thinking
            conversation.updated_at = iso_now()
            return conversation

    def ensure_deletable(self, conversation_id: str) -> None:
        with self.sessions() as session:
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
