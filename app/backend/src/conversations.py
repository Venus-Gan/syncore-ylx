from __future__ import annotations

import json

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import sessionmaker

from db_models import (
    A2UIMessageRecord,
    ApprovalRecord,
    ArtifactRecord,
    ConversationParticipantRecord,
    ConversationRecord,
    ExpertRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
    ShellApprovalRecord,
    WorkspaceExpertRecord,
    WorkspaceRecord,
    iso_now,
)
from domain.conversation_composition import (
    composition_participant_ids,
    composition_primary_id,
    filter_composition,
    normalize_next_composition,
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

    @staticmethod
    def _participant_rows(session, conversation_id: str) -> list[ConversationParticipantRecord]:
        rows = session.execute(
            select(ConversationParticipantRecord, WorkspaceExpertRecord, ExpertRecord)
            .join(
                WorkspaceExpertRecord,
                WorkspaceExpertRecord.id == ConversationParticipantRecord.workspace_expert_id,
            )
            .join(ExpertRecord, ExpertRecord.id == WorkspaceExpertRecord.expert_id)
            .where(ConversationParticipantRecord.conversation_id == conversation_id)
            .order_by(ConversationParticipantRecord.created_at, ConversationParticipantRecord.id)
        ).all()
        participants: list[ConversationParticipantRecord] = []
        for participant, instance, expert in rows:
            participant._expert_id = expert.id
            participant._expert_name = expert.name
            participant._workspace_expert_archived_at = instance.archived_at
            participant._workspace_id = instance.workspace_id
            participant._expert_archived_at = expert.archived_at
            participants.append(participant)
        return participants

    def _participant(
        self,
        session,
        conversation_id: str,
        workspace_expert_id: str,
    ) -> ConversationParticipantRecord | None:
        return next(
            (
                item
                for item in self._participant_rows(session, conversation_id)
                if item.workspace_expert_id == workspace_expert_id
            ),
            None,
        )

    @staticmethod
    def _add_participant(
        session,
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

    @staticmethod
    def _read_next_composition(session, conversation_id: str) -> dict | None:
        columns = {item["name"] for item in inspect(session.connection()).get_columns("conversations")}
        if "next_composition" not in columns:
            return None
        value = session.execute(
            text("SELECT next_composition FROM conversations WHERE id = :id"),
            {"id": conversation_id},
        ).scalar()
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return None
        return value if isinstance(value, dict) else None

    @staticmethod
    def _write_next_composition(session, conversation_id: str, value: dict | None) -> None:
        columns = {item["name"] for item in inspect(session.connection()).get_columns("conversations")}
        if "next_composition" not in columns:
            return
        session.execute(
            text("UPDATE conversations SET next_composition = :value WHERE id = :id"),
            {"id": conversation_id, "value": json.dumps(value) if value is not None else None},
        )

    @staticmethod
    def _require_idle(session, conversation_id: str) -> None:
        active = session.scalar(
            select(RunRecord.id).where(
                RunRecord.conversation_id == conversation_id,
                RunRecord.status.in_(ACTIVE_STATUSES),
            )
        )
        if active is not None:
            raise ConflictError("conversation_busy", "会话仍有活动 Run，不能修改参与者或下一轮组合")

    def _workspace_conversation(
        self,
        session,
        conversation_id: str,
        *,
        require_active: bool = True,
    ) -> ConversationRecord:
        conversation = session.get(ConversationRecord, conversation_id)
        if conversation is None:
            raise NotFoundError("conversation_not_found", "Conversation 不存在")
        if conversation.workspace_id is None:
            raise ConflictError(
                "conversation_not_workspace",
                "只有 Workspace Conversation 可以管理参与者",
            )
        if require_active and conversation.archived_at is not None:
            raise ConflictError("conversation_archived", "会话已归档，请先恢复后再操作")
        workspace = session.get(WorkspaceRecord, conversation.workspace_id)
        if workspace is None or workspace.archived_at is not None:
            raise ConflictError("workspace_archived", "所属 Workspace 已归档，请先恢复")
        return conversation

    @staticmethod
    def _participant_ids(records) -> set[str]:
        return {item.workspace_expert_id for item in records}

    def participants(self, conversation_id: str) -> list[ConversationParticipantRecord]:
        """读取参与关系；归档 Conversation 仍保留历史摘要。"""

        with self.sessions() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise NotFoundError("conversation_not_found", "Conversation 不存在")
            if conversation.workspace_id is None:
                raise ConflictError(
                    "conversation_not_workspace",
                    "只有 Workspace Conversation 可以管理参与者",
                )
            return self._participant_rows(session, conversation_id)

    def attach_participant(
        self,
        conversation_id: str,
        workspace_expert_id: str,
    ) -> ConversationParticipantRecord:
        with self.sessions.begin() as session:
            conversation = self._workspace_conversation(session, conversation_id)
            instance = session.get(WorkspaceExpertRecord, workspace_expert_id)
            if instance is None:
                raise NotFoundError("workspace_expert_not_found", "WorkspaceExpert 不存在")
            if instance.workspace_id != conversation.workspace_id:
                raise ConflictError(
                    "workspace_expert_workspace_mismatch",
                    "WorkspaceExpert 与 Conversation 不属于同一 Workspace",
                )
            if instance.archived_at is not None:
                raise ConflictError(
                    "workspace_expert_archived",
                    "已归档的 WorkspaceExpert 不能加入 Conversation",
                )
            existing = self._participant(session, conversation_id, workspace_expert_id)
            if existing is not None:
                return existing
            self._require_idle(session, conversation_id)
            self._add_participant(session, conversation_id, workspace_expert_id)
            participants = self._participant_rows(session, conversation_id)
            allowed = self._participant_ids(participants)
            current = filter_composition(self._read_next_composition(session, conversation_id), allowed)
            ids = composition_participant_ids(current)
            if workspace_expert_id not in ids:
                ids.append(workspace_expert_id)
            primary = composition_primary_id(current) or workspace_expert_id
            updated = normalize_next_composition(primary, ids)
            self._write_next_composition(session, conversation_id, updated)
            conversation._next_composition = updated
            conversation.updated_at = iso_now()
            return next(item for item in participants if item.workspace_expert_id == workspace_expert_id)

    def detach_participant(self, conversation_id: str, workspace_expert_id: str) -> None:
        with self.sessions.begin() as session:
            conversation = self._workspace_conversation(session, conversation_id)
            existing = self._participant(session, conversation_id, workspace_expert_id)
            if existing is None:
                return
            self._require_idle(session, conversation_id)
            session.delete(existing)
            session.flush()
            participants = self._participant_rows(session, conversation_id)
            allowed = self._participant_ids(participants)
            updated = filter_composition(self._read_next_composition(session, conversation_id), allowed)
            self._write_next_composition(session, conversation_id, updated)
            conversation._next_composition = updated
            conversation.updated_at = iso_now()

    def update_next_composition(
        self,
        conversation_id: str,
        next_composition: dict | None,
    ) -> ConversationRecord:
        with self.sessions.begin() as session:
            conversation = self._workspace_conversation(session, conversation_id)
            self._require_idle(session, conversation_id)
            participants = self._participant_rows(session, conversation_id)
            attached = {item.workspace_expert_id: item for item in participants}
            requested = (
                next_composition.get("participant_workspace_expert_ids", [])
                if isinstance(next_composition, dict)
                else []
            )
            primary = (
                next_composition.get("primary_workspace_expert_id") if isinstance(next_composition, dict) else None
            )
            for workspace_expert_id in requested:
                if workspace_expert_id not in attached:
                    raise ValidationError(
                        "next_composition_invalid",
                        "下一轮组合包含未加入 Conversation 的参与者",
                    )
                participant = attached[workspace_expert_id]
                if participant._workspace_id != conversation.workspace_id:
                    raise ConflictError(
                        "workspace_expert_workspace_mismatch",
                        "WorkspaceExpert 与 Conversation 不属于同一 Workspace",
                    )
                if participant._workspace_expert_archived_at is not None:
                    raise ValidationError(
                        "next_composition_invalid",
                        "已归档的参与者不能进入下一轮组合",
                    )
            if primary is not None and primary not in requested:
                raise ValidationError(
                    "next_composition_invalid",
                    "主执行者必须是下一轮组合中的参与者",
                )
            if primary is not None:
                if attached[primary]._workspace_expert_archived_at is not None:
                    raise ValidationError(
                        "next_composition_invalid",
                        "已归档的参与者不能担任下一轮主执行者",
                    )
                if attached[primary]._expert_archived_at is not None:
                    raise ConflictError(
                        "expert_archived",
                        "所属 Expert 已归档，不能担任下一轮主执行者",
                    )
            self._write_next_composition(session, conversation_id, next_composition)
            conversation._next_composition = next_composition
            conversation.updated_at = iso_now()
            conversation._participants = participants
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
            session.query(ShellApprovalRecord).filter(
                ShellApprovalRecord.conversation_id == conversation_id
            ).delete(synchronize_session=False)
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
            tables = set(inspect(session.connection()).get_table_names())
            if "conversation_participants" in tables:
                session.query(ConversationParticipantRecord).filter(
                    ConversationParticipantRecord.conversation_id == conversation_id
                ).delete(synchronize_session=False)
            session.delete(conversation)
