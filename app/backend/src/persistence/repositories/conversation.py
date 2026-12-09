from __future__ import annotations

from sqlalchemy import desc, select, update
from sqlalchemy.orm import Session

from db_models import (
    A2UIMessageRecord,
    ConversationRecord,
    ExpertRecord,
    LegacyProfileRecord,
    MessageRecord,
    WorkspaceRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
)
from errors import WorkbenchError
from persistence.repositories.ownership import legacy_profile_ownership


class ConversationRepository:
    """Conversation、消息与 A2UI 消息的持久化细节；事务由调用方持有。"""

    def get(self, session: Session, conversation_id: str) -> ConversationRecord:
        conversation = session.get(ConversationRecord, conversation_id)
        if conversation is None:
            raise WorkbenchError("conversation_not_found", "Conversation 不存在", 404)
        return conversation

    def create(self, session: Session, legacy_profile_id: str, title: str) -> ConversationRecord:
        legacy_profile = session.get(LegacyProfileRecord, legacy_profile_id)
        if legacy_profile is None:
            raise WorkbenchError("profile_not_found", "旧 default Profile 不存在", 404)
        workspace_id, expert_owner_id = legacy_profile_ownership(session, legacy_profile)
        if (workspace_id is None) == (expert_owner_id is None):
            raise WorkbenchError("profile_owner_invalid", "旧 Profile 没有唯一的新所有权", 500)
        conversation = ConversationRecord(
            legacy_profile=legacy_profile,
            legacy_profile_id=legacy_profile.id,
            workspace_id=workspace_id,
            expert_owner_id=expert_owner_id,
            title=title,
        )
        session.add(conversation)
        session.flush()
        return conversation

    def list_for_owner(
        self,
        session: Session,
        *,
        workspace_id: str | None = None,
        expert_owner_id: str | None = None,
        archived: bool = False,
    ) -> list[ConversationRecord]:
        query = (
            select(ConversationRecord)
            .outerjoin(WorkspaceRecord, WorkspaceRecord.id == ConversationRecord.workspace_id)
            .outerjoin(ExpertRecord, ExpertRecord.id == ConversationRecord.expert_owner_id)
            .where(
                (ConversationRecord.workspace_id.is_not(None) & WorkspaceRecord.archived_at.is_(None))
                | (ConversationRecord.expert_owner_id.is_not(None) & ExpertRecord.archived_at.is_(None))
            )
        )
        query = query.where(
            ConversationRecord.archived_at.is_not(None) if archived else ConversationRecord.archived_at.is_(None)
        )
        if workspace_id:
            query = query.where(ConversationRecord.workspace_id == workspace_id)
        if expert_owner_id:
            query = query.where(ConversationRecord.expert_owner_id == expert_owner_id)
        return list(session.scalars(query.order_by(desc(ConversationRecord.updated_at))))

    def default_for_workspace(self, session: Session, workspace_id: str) -> ConversationRecord | None:
        return session.scalar(
            select(ConversationRecord)
            .where(
                ConversationRecord.workspace_id == workspace_id,
                ConversationRecord.archived_at.is_(None),
            )
            .order_by(ConversationRecord.created_at)
        )

    def add_message(
        self,
        session: Session,
        conversation_id: str,
        run_id: str | None,
        role: str,
        content: str,
    ) -> MessageRecord:
        message = MessageRecord(
            conversation_id=conversation_id,
            run_id=run_id,
            role=role,
            content=content,
        )
        session.add(message)
        session.flush()
        return message

    def add_a2ui(
        self,
        session: Session,
        conversation_id: str,
        run_id: str,
        surface_id: str,
        payload: dict,
    ) -> A2UIMessageRecord:
        message = A2UIMessageRecord(
            conversation_id=conversation_id,
            run_id=run_id,
            surface_id=surface_id,
            payload=payload,
        )
        session.add(message)
        session.flush()
        return message

    def messages(self, session: Session, conversation_id: str) -> list[MessageRecord]:
        return list(
            session.scalars(
                select(MessageRecord)
                .where(MessageRecord.conversation_id == conversation_id)
                .order_by(MessageRecord.created_at)
            )
        )

    def a2ui_messages(self, session: Session, conversation_id: str) -> list[A2UIMessageRecord]:
        return list(
            session.scalars(
                select(A2UIMessageRecord)
                .where(A2UIMessageRecord.conversation_id == conversation_id)
                .order_by(A2UIMessageRecord.created_at)
            )
        )

    def user_message_for_run(self, session: Session, run_id: str) -> MessageRecord | None:
        return session.scalar(
            select(MessageRecord).where(
                MessageRecord.run_id == run_id,
                MessageRecord.role == "user",
            )
        )

    def touch_for_new_run(self, session: Session, conversation_id: str, message: str) -> None:
        conversation = session.get(ConversationRecord, conversation_id)
        if conversation is None:
            return
        if conversation.title_source == "auto":
            conversation.title = message.strip().splitlines()[0][:72]
        conversation.updated_at = iso_now()

    def runtime_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        conversations = list(
            session.scalars(select(ConversationRecord).where(ConversationRecord.provider_id == provider_id))
        )
        runtime_ids: set[str] = set()
        workspace_ids = {
            conversation.workspace_id
            for conversation in conversations
            if conversation.workspace_id is not None and conversation.expert_owner_id is None
        }
        if workspace_ids:
            runtime_ids.update(
                session.scalars(
                    select(WorkspaceRuntimeConfigRecord.runtime_id).where(
                        WorkspaceRuntimeConfigRecord.workspace_id.in_(workspace_ids)
                    )
                )
            )
        runtime_ids.update(
            conversation.expert_owner_id for conversation in conversations if conversation.expert_owner_id is not None
        )
        return runtime_ids

    def reference_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return set(session.scalars(select(ConversationRecord.id).where(ConversationRecord.provider_id == provider_id)))

    def detach_provider(self, session: Session, provider_id: str) -> set[str]:
        runtime_ids = self.runtime_ids_for_provider(session, provider_id)
        session.execute(
            update(ConversationRecord)
            .where(ConversationRecord.provider_id == provider_id)
            .values(provider_id=None, model=None, thinking=None, reasoning_level=None, updated_at=iso_now())
        )
        return runtime_ids
