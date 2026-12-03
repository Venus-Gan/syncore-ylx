from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import create_engine, desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from db_models import (
    A2UIMessageRecord,
    AgentProfileRecord,
    ArtifactRecord,
    Base,
    ConversationRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
    iso_now,
)

ACTIVE_STATUSES = ("pending", "running", "waiting_for_approval", "cancelling")
TERMINAL_STATUSES = ("succeeded", "failed", "cancelled", "interrupted")


class WorkbenchError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class WorkbenchStore:
    def __init__(self, database_url: str):
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        self.engine = create_engine(database_url, connect_args=connect_args)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    def ensure_default(self, model: str, workspace: Path) -> tuple[AgentProfileRecord, ConversationRecord]:
        with self.sessions.begin() as session:
            profile = session.scalar(select(AgentProfileRecord).where(AgentProfileRecord.name == "Syncore Studio"))
            if profile is None:
                profile = AgentProfileRecord(
                    name="Syncore Studio",
                    model=model,
                    prompt=(
                        "你是 syncore 工作台中的本地 Agent。回答清晰、真诚，需要展示数据时使用受信 A2UI 表格；"
                        "写入文件前必须请求用户审批。"
                    ),
                    workspace=str(workspace),
                )
                session.add(profile)
                session.flush()
            else:
                profile.model = model
            conversation = session.scalar(
                select(ConversationRecord)
                .where(ConversationRecord.profile_id == profile.id)
                .order_by(ConversationRecord.created_at)
            )
            if conversation is None:
                conversation = ConversationRecord(profile_id=profile.id, title="探索 Agent 工作台")
                session.add(conversation)
                session.flush()
            return profile, conversation

    def list_profiles(self) -> list[AgentProfileRecord]:
        with self.sessions() as session:
            return list(session.scalars(select(AgentProfileRecord).order_by(AgentProfileRecord.created_at)))

    def list_conversations(self, profile_id: str | None = None) -> list[ConversationRecord]:
        with self.sessions() as session:
            query = select(ConversationRecord)
            if profile_id:
                query = query.where(ConversationRecord.profile_id == profile_id)
            return list(session.scalars(query.order_by(desc(ConversationRecord.updated_at))))

    def get_profile(self, profile_id: str) -> AgentProfileRecord:
        with self.sessions() as session:
            profile = session.get(AgentProfileRecord, profile_id)
            if profile is None:
                raise WorkbenchError("profile_not_found", "AgentProfile 不存在", 404)
            return profile

    def get_conversation(self, conversation_id: str) -> ConversationRecord:
        with self.sessions() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise WorkbenchError("conversation_not_found", "Conversation 不存在", 404)
            return conversation

    def get_run(self, run_id: str) -> RunRecord:
        with self.sessions() as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            return run

    def create_conversation(self, profile_id: str, title: str) -> ConversationRecord:
        self.get_profile(profile_id)
        with self.sessions.begin() as session:
            conversation = ConversationRecord(profile_id=profile_id, title=title)
            session.add(conversation)
            session.flush()
            return conversation

    def update_profile(self, profile_id: str, name: str | None, prompt: str | None) -> AgentProfileRecord:
        with self.sessions.begin() as session:
            profile = session.get(AgentProfileRecord, profile_id)
            if profile is None:
                raise WorkbenchError("profile_not_found", "AgentProfile 不存在", 404)
            active = session.scalar(
                select(RunRecord)
                .join(ConversationRecord, ConversationRecord.id == RunRecord.conversation_id)
                .where(ConversationRecord.profile_id == profile_id, RunRecord.status.in_(ACTIVE_STATUSES))
            )
            if active:
                raise WorkbenchError("profile_busy", "Agent 仍有活动 Run，不能更新配置")
            if name is not None:
                profile.name = name
            if prompt is not None:
                profile.prompt = prompt
            profile.updated_at = iso_now()
            return profile

    def create_run(self, conversation_id: str, operation_id: str, message: str) -> tuple[RunRecord, bool]:
        self.get_conversation(conversation_id)
        try:
            with self.sessions.begin() as session:
                existing = session.scalar(
                    select(RunRecord).where(
                        RunRecord.conversation_id == conversation_id,
                        RunRecord.operation_id == operation_id,
                    )
                )
                if existing:
                    original = session.scalar(
                        select(MessageRecord).where(
                            MessageRecord.run_id == existing.id,
                            MessageRecord.role == "user",
                        )
                    )
                    if original and original.content != message:
                        raise WorkbenchError("operation_id_conflict", "同一 operation_id 不能用于不同消息")
                    return existing, True
                active = session.scalar(
                    select(RunRecord).where(
                        RunRecord.conversation_id == conversation_id,
                        RunRecord.status.in_(ACTIVE_STATUSES),
                    )
                )
                if active:
                    raise WorkbenchError("run_already_active", "当前会话已有活动 Run")
                run = RunRecord(conversation_id=conversation_id, operation_id=operation_id, status="pending")
                session.add(run)
                session.flush()
                session.add(
                    MessageRecord(
                        conversation_id=conversation_id,
                        run_id=run.id,
                        role="user",
                        content=message,
                    )
                )
                conversation = session.get(ConversationRecord, conversation_id)
                if conversation:
                    conversation.title = message.strip().splitlines()[0][:72]
                    conversation.updated_at = iso_now()
                return run, False
        except IntegrityError as exc:
            with self.sessions() as session:
                existing = session.scalar(
                    select(RunRecord).where(
                        RunRecord.conversation_id == conversation_id,
                        RunRecord.operation_id == operation_id,
                    )
                )
                if existing:
                    return existing, True
            raise WorkbenchError("run_already_active", "当前会话已有活动 Run") from exc

    def set_run_status(self, run_id: str, status: str, error: str | None = None) -> RunRecord:
        with self.sessions.begin() as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            run.status = status
            run.error = error
            run.updated_at = iso_now()
            return run

    def next_seq(self, run_id: str) -> int:
        with self.sessions.begin() as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            run.seq += 1
            run.updated_at = iso_now()
            return run.seq

    def add_event(self, run: RunRecord, seq: int, event_type: str, payload: dict) -> None:
        with self.sessions.begin() as session:
            session.add(
                RunEventRecord(
                    run_id=run.id,
                    seq=seq,
                    conversation_id=run.conversation_id,
                    operation_id=run.operation_id,
                    type=event_type,
                    payload=payload,
                )
            )

    def complete_message(self, run: RunRecord, content: str) -> MessageRecord:
        with self.sessions.begin() as session:
            message = MessageRecord(
                conversation_id=run.conversation_id,
                run_id=run.id,
                role="assistant",
                content=content,
            )
            session.add(message)
            session.flush()
            return message

    def save_a2ui(self, run: RunRecord, surface_id: str, payload: dict) -> A2UIMessageRecord:
        with self.sessions.begin() as session:
            message = A2UIMessageRecord(
                conversation_id=run.conversation_id,
                run_id=run.id,
                surface_id=surface_id,
                payload=payload,
            )
            session.add(message)
            session.flush()
            return message

    def save_artifact(
        self,
        run: RunRecord,
        profile_id: str,
        name: str,
        relative_path: str,
        content_type: str,
        size: int,
    ) -> ArtifactRecord:
        with self.sessions.begin() as session:
            artifact = ArtifactRecord(
                profile_id=profile_id,
                run_id=run.id,
                name=name,
                relative_path=relative_path,
                content_type=content_type,
                size=size,
            )
            session.add(artifact)
            session.flush()
            return artifact

    def snapshot(self, conversation_id: str) -> dict:
        with self.sessions() as session:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise WorkbenchError("conversation_not_found", "Conversation 不存在", 404)
            profile = session.get(AgentProfileRecord, conversation.profile_id)
            runs = list(
                session.scalars(
                    select(RunRecord)
                    .where(RunRecord.conversation_id == conversation_id)
                    .order_by(desc(RunRecord.created_at))
                )
            )
            messages = list(
                session.scalars(
                    select(MessageRecord)
                    .where(MessageRecord.conversation_id == conversation_id)
                    .order_by(MessageRecord.created_at)
                )
            )
            a2ui = list(
                session.scalars(
                    select(A2UIMessageRecord)
                    .where(A2UIMessageRecord.conversation_id == conversation_id)
                    .order_by(A2UIMessageRecord.created_at)
                )
            )
            artifacts = list(
                session.scalars(
                    select(ArtifactRecord)
                    .where(ArtifactRecord.profile_id == conversation.profile_id)
                    .order_by(desc(ArtifactRecord.created_at))
                )
            )
            active = next((run for run in runs if run.status in ACTIVE_STATUSES), None)
            focus = active or (runs[0] if runs else None)
            return {
                "profile": profile,
                "conversation": conversation,
                "runs": runs,
                "messages": messages,
                "a2ui_messages": a2ui,
                "artifacts": artifacts,
                "active_run_id": active.id if active else None,
                "last_seq": focus.seq if focus else 0,
                "draft": "",
            }

    def interrupt_active_runs(self) -> int:
        with self.sessions.begin() as session:
            runs = list(session.scalars(select(RunRecord).where(RunRecord.status.in_(ACTIVE_STATUSES))))
            for run in runs:
                run.status = "interrupted"
                run.error = "后端重启，运行已中断"
                run.updated_at = iso_now()
            return len(runs)

    def durable_events(self, run_id: str, after: int) -> Iterable[RunEventRecord]:
        with self.sessions() as session:
            return list(
                session.scalars(
                    select(RunEventRecord)
                    .where(RunEventRecord.run_id == run_id, RunEventRecord.seq > after)
                    .order_by(RunEventRecord.seq)
                )
            )
