from __future__ import annotations

import json

from sqlalchemy import bindparam, desc, inspect, select, text, update
from sqlalchemy.orm import Session

from db_models import (
    A2UIMessageRecord,
    ConversationParticipantRecord,
    ConversationRecord,
    ExpertRecord,
    MessageRecord,
    WorkspaceExpertRecord,
    WorkspaceRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
)
from errors import WorkbenchError


class ConversationRepository:
    """Conversation、消息与 A2UI 消息的持久化细节；事务由调用方持有。"""

    def get(self, session: Session, conversation_id: str) -> ConversationRecord:
        conversation = session.get(ConversationRecord, conversation_id)
        if conversation is None:
            raise WorkbenchError("conversation_not_found", "Conversation 不存在", 404)
        return conversation

    def create(
        self,
        session: Session,
        *,
        workspace_id: str | None,
        expert_owner_id: str | None,
        title: str,
    ) -> ConversationRecord:
        if (workspace_id is None) == (expert_owner_id is None):
            raise WorkbenchError("conversation_owner_invalid", "Conversation 必须恰好有一个所有者", 500)
        conversation = ConversationRecord(
            workspace_id=workspace_id,
            expert_owner_id=expert_owner_id,
            title=title,
        )
        session.add(conversation)
        session.flush()
        return conversation

    def participants_for_conversations(
        self,
        session: Session,
        conversation_ids: list[str],
    ) -> dict[str, list[ConversationParticipantRecord]]:
        """批量读取参与关系，并附加实例与 Expert 摘要供读模型使用。"""

        grouped: dict[str, list[ConversationParticipantRecord]] = {
            conversation_id: [] for conversation_id in conversation_ids
        }
        if not conversation_ids:
            return grouped
        rows = session.execute(
            select(
                ConversationParticipantRecord,
                WorkspaceExpertRecord,
                ExpertRecord,
            )
            .join(
                WorkspaceExpertRecord,
                WorkspaceExpertRecord.id == ConversationParticipantRecord.workspace_expert_id,
            )
            .join(ExpertRecord, ExpertRecord.id == WorkspaceExpertRecord.expert_id)
            .where(ConversationParticipantRecord.conversation_id.in_(conversation_ids))
            .order_by(
                ConversationParticipantRecord.created_at,
                ConversationParticipantRecord.id,
            )
        ).all()
        for participant, instance, expert in rows:
            participant._expert_id = expert.id
            participant._expert_name = expert.name
            participant._workspace_expert_archived_at = instance.archived_at
            participant._workspace_id = instance.workspace_id
            participant._expert_archived_at = expert.archived_at
            grouped.setdefault(participant.conversation_id, []).append(participant)
        return grouped

    @staticmethod
    def _decode_composition(value) -> dict | None:
        if value is None:
            return value
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return None
        return value if isinstance(value, dict) else None

    def attach_participants(self, session: Session, conversations: list[ConversationRecord]) -> None:
        if not conversations:
            return
        tables = set(inspect(session.connection()).get_table_names())
        grouped = (
            self.participants_for_conversations(session, [item.id for item in conversations])
            if "conversation_participants" in tables
            else {item.id: [] for item in conversations}
        )
        columns = {item["name"] for item in inspect(session.connection()).get_columns("conversations")}
        compositions: dict[str, dict | None] = {item.id: None for item in conversations}
        if "next_composition" in columns:
            ids = [item.id for item in conversations]
            rows = session.execute(
                text("SELECT id, next_composition FROM conversations WHERE id IN :ids").bindparams(
                    bindparam("ids", expanding=True)
                ),
                {"ids": ids},
            ).all()
            for conversation_id, raw in rows:
                compositions[conversation_id] = self._decode_composition(raw)
        for conversation in conversations:
            conversation._participants = grouped.get(conversation.id, [])
            conversation._next_composition = compositions.get(conversation.id)

    def participants(self, session: Session, conversation_id: str) -> list[ConversationParticipantRecord]:
        return self.participants_for_conversations(session, [conversation_id]).get(conversation_id, [])

    def participant(self, session: Session, conversation_id: str, workspace_expert_id: str):
        rows = self.participants_for_conversations(session, [conversation_id]).get(conversation_id, [])
        return next((item for item in rows if item.workspace_expert_id == workspace_expert_id), None)

    def add_participant(
        self,
        session: Session,
        conversation_id: str,
        workspace_expert_id: str,
    ) -> ConversationParticipantRecord:
        participant = ConversationParticipantRecord(
            conversation_id=conversation_id,
            workspace_expert_id=workspace_expert_id,
            role="participant",
            created_at=iso_now(),
        )
        session.add(participant)
        session.flush()
        return participant

    def delete_participant(self, session: Session, participant: ConversationParticipantRecord) -> None:
        session.delete(participant)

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
                # Expert 归档后其直属会话仍保留在历史列表中；只限制新建会话与执行。
                | ConversationRecord.expert_owner_id.is_not(None)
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
