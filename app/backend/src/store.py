from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, desc, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from approval_actions import approval_expiry, hash_action, normalize_hitl_event, public_approval
from db_models import (
    A2UIMessageRecord,
    AgentProfileRecord,
    ApprovalRecord,
    ArtifactRecord,
    Base,
    ConversationRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
    WorkspaceRecord,
    iso_now,
    new_id,
)
from errors import ConflictError, WorkbenchError
from sqlite_config import install_sqlite_pragmas, sqlite_connect_args

ACTIVE_STATUSES = ("pending", "running", "waiting_for_approval", "cancelling")
TERMINAL_STATUSES = ("succeeded", "failed", "cancelled", "interrupted")
RUN_STATUSES = ("pending", "running", "waiting_for_approval", "cancelling", *TERMINAL_STATUSES)
RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"running", "waiting_for_approval", "cancelling", "cancelled", "interrupted", "failed"}),
    "running": frozenset({"waiting_for_approval", "cancelling", "succeeded", "failed", "cancelled", "interrupted"}),
    "waiting_for_approval": frozenset({"running", "cancelling", "failed", "cancelled", "interrupted"}),
    "cancelling": frozenset({"cancelled", "interrupted"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "interrupted": frozenset(),
}
DEFAULT_PROFILE_NAME = "Syncore Studio"


@dataclass(frozen=True)
class ConversationRunStatus:
    active_run_status: str | None
    latest_run_status: str | None


def project_conversation_run_status(statuses: Iterable[str]) -> ConversationRunStatus:
    """从按 created_at 倒序排列的 Run 状态中投影活动状态与最近终态。"""
    ordered = tuple(statuses)
    active = next((status for status in ordered if status in ACTIVE_STATUSES), None)
    latest_terminal = next((status for status in ordered if status in TERMINAL_STATUSES), None)
    return ConversationRunStatus(active_run_status=active, latest_run_status=latest_terminal)


DEFAULT_PROFILE_PROMPT = (
    "你是 syncore 工作台中的本地 Agent。回答清晰、真诚，需要展示数据时使用受信 A2UI 表格；写入文件前必须请求用户审批。"
)


class WorkbenchStore:
    def __init__(self, database_url: str, data_dir: Path | None = None):
        self.engine = create_engine(database_url, connect_args=sqlite_connect_args(database_url))
        install_sqlite_pragmas(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.data_dir = (data_dir or Path.cwd()).expanduser().resolve()

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    @staticmethod
    def _ensure_private_dir(path: Path) -> Path:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)
        return path.resolve()

    def ensure_workspace(self, root_path: Path | str, name: str, kind: str = "user") -> WorkspaceRecord:
        # 用户 Workspace 可能是已有项目目录，只对新建目录设置权限，不修改既有目录 mode。
        candidate = Path(root_path).expanduser()
        candidate.mkdir(mode=0o700, parents=True, exist_ok=True)
        resolved = candidate.resolve()
        with self.sessions.begin() as session:
            workspace = session.scalar(select(WorkspaceRecord).where(WorkspaceRecord.root_path == str(resolved)))
            if workspace is None:
                workspace = WorkspaceRecord(
                    name=name,
                    root_path=str(resolved),
                    kind=kind,
                    last_opened_at=iso_now(),
                )
                session.add(workspace)
                session.flush()
            elif workspace.archived_at is None:
                workspace.last_opened_at = iso_now()
                workspace.updated_at = iso_now()
            return workspace

    def ensure_bootstrap(
        self,
        model: str,
        workspace_root: Path,
        workspace_name: str = "默认工作区",
    ) -> tuple[AgentProfileRecord, ConversationRecord]:
        current = self.ensure_workspace(workspace_root, workspace_name)
        with self.sessions.begin() as session:
            workspaces = list(
                session.scalars(
                    select(WorkspaceRecord)
                    .where(WorkspaceRecord.archived_at.is_(None))
                    .order_by(WorkspaceRecord.created_at)
                )
            )
            for workspace in workspaces:
                profile = session.scalar(
                    select(AgentProfileRecord).where(
                        AgentProfileRecord.workspace_id == workspace.id,
                        AgentProfileRecord.kind == "default",
                    )
                )
                if profile is None:
                    profile_id = new_id()
                    profile = AgentProfileRecord(
                        id=profile_id,
                        workspace_id=workspace.id,
                        kind="default",
                        name=DEFAULT_PROFILE_NAME,
                        model=model,
                        prompt=DEFAULT_PROFILE_PROMPT,
                        agent_home=str(self.data_dir / "agents" / profile_id),
                    )
                    session.add(profile)
                    session.flush()
                expected_home = self.data_dir / "agents" / profile.id
                if not profile.agent_home or not Path(profile.agent_home).exists():
                    profile.agent_home = str(expected_home)
                self._ensure_private_dir(Path(profile.agent_home))

            current = session.get(WorkspaceRecord, current.id)
            if current is None or current.archived_at is not None:
                current = workspaces[0] if workspaces else None
            if current is None:
                raise WorkbenchError("workspace_not_found", "当前没有活跃 Workspace", 404)
            profile = session.scalar(
                select(AgentProfileRecord).where(
                    AgentProfileRecord.workspace_id == current.id,
                    AgentProfileRecord.kind == "default",
                )
            )
            if profile is None:
                raise WorkbenchError("profile_not_found", "当前 Workspace 没有默认专家", 500)
            conversation = session.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.profile_id == profile.id,
                    ConversationRecord.archived_at.is_(None),
                )
                .order_by(ConversationRecord.created_at)
            )
            if conversation is None:
                conversation = ConversationRecord(profile_id=profile.id, title="探索 Agent 工作台")
                session.add(conversation)
                session.flush()
            return profile, conversation

    def ensure_default(self, model: str, workspace: Path) -> tuple[AgentProfileRecord, ConversationRecord]:
        return self.ensure_bootstrap(model, workspace)

    def list_workspaces(self, archived: bool = False) -> list[WorkspaceRecord]:
        with self.sessions() as session:
            query = select(WorkspaceRecord)
            query = query.where(
                WorkspaceRecord.archived_at.is_not(None) if archived else WorkspaceRecord.archived_at.is_(None)
            )
            return list(
                session.scalars(
                    query.order_by(
                        desc(WorkspaceRecord.last_opened_at),
                        WorkspaceRecord.created_at,
                    )
                )
            )

    def get_workspace(self, workspace_id: str) -> WorkspaceRecord:
        with self.sessions() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise WorkbenchError("workspace_not_found", "Workspace 不存在", 404)
            return workspace

    def current_workspace_id(self) -> str:
        workspaces = self.list_workspaces()
        if not workspaces:
            raise WorkbenchError("workspace_not_found", "当前没有可用 Workspace", 500)
        return workspaces[0].id

    def default_profile_for_workspace(self, workspace_id: str | None) -> AgentProfileRecord:
        resolved_id = workspace_id or self.current_workspace_id()
        workspace = self.get_workspace(resolved_id)
        if workspace.archived_at is not None:
            raise ConflictError("workspace_archived", "已归档的工作区不能创建会话，请先恢复")
        with self.sessions() as session:
            profile = session.scalar(
                select(AgentProfileRecord).where(
                    AgentProfileRecord.workspace_id == resolved_id,
                    AgentProfileRecord.kind == "default",
                )
            )
            if profile is None:
                raise WorkbenchError("profile_not_found", "Workspace 没有默认专家", 404)
            return profile

    def list_profiles(self) -> list[AgentProfileRecord]:
        with self.sessions() as session:
            return list(
                session.scalars(
                    select(AgentProfileRecord).order_by(
                        AgentProfileRecord.workspace_id,
                        AgentProfileRecord.created_at,
                    )
                )
            )

    @staticmethod
    def _attach_conversation_run_statuses(
        session,
        conversations: list[ConversationRecord],
    ) -> list[ConversationRecord]:
        """一次批量查询为整页 Conversation 附加真实 Run 投影与待处理审批类型，避免逐条查询。"""
        if not conversations:
            return conversations
        conversation_ids = [conversation.id for conversation in conversations]
        # 相关子查询与 Run 状态同属一条语句，保持列表接口的批量查询预算不变。
        pending_kind = (
            select(ApprovalRecord.kind)
            .where(
                ApprovalRecord.conversation_id == RunRecord.conversation_id,
                ApprovalRecord.status == "pending",
            )
            .order_by(desc(ApprovalRecord.created_at))
            .limit(1)
            .scalar_subquery()
        )
        rows = session.execute(
            select(RunRecord.conversation_id, RunRecord.status, pending_kind.label("pending_approval_kind"))
            .where(RunRecord.conversation_id.in_(conversation_ids))
            .order_by(
                RunRecord.conversation_id,
                desc(RunRecord.created_at),
                desc(RunRecord.id),
            )
        )
        grouped: dict[str, list[str]] = {conversation_id: [] for conversation_id in conversation_ids}
        kinds: dict[str, str] = {}
        for conversation_id, status, kind in rows:
            grouped[conversation_id].append(status)
            if kind is not None:
                kinds.setdefault(conversation_id, kind)
        for conversation in conversations:
            projection = project_conversation_run_status(grouped[conversation.id])
            conversation._active_run_status = projection.active_run_status
            conversation._latest_run_status = projection.latest_run_status
            # 只有真正停在等待审批时才暴露类型，避免残留 pending 记录误导调用方。
            conversation._pending_approval_kind = (
                kinds.get(conversation.id) if projection.active_run_status == "waiting_for_approval" else None
            )
        return conversations

    def list_conversations(
        self,
        profile_id: str | None = None,
        *,
        archived: bool = False,
    ) -> list[ConversationRecord]:
        with self.sessions() as session:
            query = (
                select(ConversationRecord)
                .join(AgentProfileRecord, AgentProfileRecord.id == ConversationRecord.profile_id)
                .join(WorkspaceRecord, WorkspaceRecord.id == AgentProfileRecord.workspace_id)
                .where(WorkspaceRecord.archived_at.is_(None))
            )
            query = query.where(
                ConversationRecord.archived_at.is_not(None) if archived else ConversationRecord.archived_at.is_(None)
            )
            if profile_id:
                query = query.where(ConversationRecord.profile_id == profile_id)
            conversations = list(session.scalars(query.order_by(desc(ConversationRecord.updated_at))))
            return self._attach_conversation_run_statuses(session, conversations)

    def project_conversation(self, conversation: ConversationRecord) -> ConversationRecord:
        """为单个 Conversation 响应附加与列表一致的 Run 投影。"""
        with self.sessions() as session:
            return self._attach_conversation_run_statuses(session, [conversation])[0]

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

    def find_run_by_operation(self, conversation_id: str, operation_id: str) -> RunRecord | None:
        with self.sessions() as session:
            return session.scalar(
                select(RunRecord).where(
                    RunRecord.conversation_id == conversation_id,
                    RunRecord.operation_id == operation_id,
                )
            )

    def active_run_for_conversation(self, conversation_id: str) -> RunRecord | None:
        with self.sessions() as session:
            return session.scalar(
                select(RunRecord).where(
                    RunRecord.conversation_id == conversation_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
            )

    def create_conversation(self, workspace_id: str | None, title: str) -> ConversationRecord:
        profile = self.default_profile_for_workspace(workspace_id)
        with self.sessions.begin() as session:
            profile = session.get(AgentProfileRecord, profile.id)
            if profile is None:
                raise WorkbenchError("profile_not_found", "默认专家不存在", 404)
            conversation = ConversationRecord(profile=profile, profile_id=profile.id, title=title)
            session.add(conversation)
            session.flush()
            return conversation

    def update_profile(
        self,
        profile_id: str,
        name: str | None,
        prompt: str | None,
        provider_id: str | None = None,
        model: str | None = None,
        provider_id_set: bool = False,
        thinking: bool | None = None,
        thinking_set: bool = False,
        reasoning_level: str | None = None,
        reasoning_level_set: bool = False,
    ) -> AgentProfileRecord:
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
            material_change = False
            if name is not None and profile.name != name:
                profile.name = name
                material_change = True
            if prompt is not None and profile.prompt != prompt:
                profile.prompt = prompt
                material_change = True
            if material_change:
                profile.runtime_revision = (profile.runtime_revision or 1) + 1
            if provider_id_set:
                profile.provider_id = provider_id
            if model is not None:
                profile.model = model
            if thinking_set:
                profile.thinking = thinking
            if reasoning_level_set:
                profile.reasoning_level = reasoning_level
            profile.updated_at = iso_now()
            return profile

    def create_run(
        self,
        conversation_id: str,
        operation_id: str,
        message: str,
        runtime_request=None,
    ) -> tuple[RunRecord, bool]:
        conversation = self.get_conversation(conversation_id)
        profile = self.get_profile(conversation.profile_id)
        snapshot = (
            runtime_request.run_snapshot()
            if runtime_request is not None
            else {
                "workspace_id": conversation.workspace_id,
                "runtime_id": conversation.profile_id,
                "provider_id": conversation.provider_id
                if conversation.provider_id is not None
                else profile.provider_id,
                "model": conversation.model or profile.model,
                "thinking": conversation.thinking if conversation.thinking is not None else profile.thinking,
                "reasoning_level": (
                    conversation.reasoning_level
                    if conversation.reasoning_level is not None
                    else profile.reasoning_level
                ),
                "runtime_revision": profile.runtime_revision or 1,
                "config_hash": "",
                "a2ui_enabled": bool(profile.a2ui_enabled),
            }
        )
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
                run = RunRecord(
                    conversation_id=conversation_id,
                    operation_id=operation_id,
                    status="pending",
                    **snapshot,
                )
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
                    if conversation.title_source == "auto":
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

    def profile_ids_for_provider(self, provider_id: str) -> set[str]:
        with self.sessions() as session:
            profile_ids = set(
                session.scalars(select(AgentProfileRecord.id).where(AgentProfileRecord.provider_id == provider_id))
            )
            profile_ids.update(
                session.scalars(
                    select(ConversationRecord.profile_id).where(ConversationRecord.provider_id == provider_id)
                )
            )
            profile_ids.update(
                session.scalars(
                    select(ConversationRecord.profile_id)
                    .join(RunRecord, RunRecord.conversation_id == ConversationRecord.id)
                    .where(RunRecord.provider_id == provider_id)
                )
            )
            return profile_ids

    def provider_reference_ids(self, provider_id: str) -> set[str]:
        """删除 Provider 前检查专家、会话与历史 Run 的所有引用。"""
        with self.sessions() as session:
            references: set[str] = set()
            references.update(
                f"profile:{value}"
                for value in session.scalars(
                    select(AgentProfileRecord.id).where(AgentProfileRecord.provider_id == provider_id)
                )
            )
            references.update(
                f"conversation:{value}"
                for value in session.scalars(
                    select(ConversationRecord.id).where(ConversationRecord.provider_id == provider_id)
                )
            )
            references.update(
                f"run:{value}"
                for value in session.scalars(select(RunRecord.id).where(RunRecord.provider_id == provider_id))
            )
            return references

    def provider_active_run_ids(self, provider_id: str) -> set[str]:
        """删除前只阻止仍引用该 Provider 的活动 Run。"""
        with self.sessions() as session:
            return set(
                session.scalars(
                    select(RunRecord.id).where(
                        RunRecord.provider_id == provider_id,
                        RunRecord.status.in_(ACTIVE_STATUSES),
                    )
                )
            )

    def detach_provider(self, provider_id: str, session) -> set[str]:
        """解除当前绑定并返回需要失效的 Profile；历史 Run 快照保持不变。"""
        profile_ids = set(
            session.scalars(select(AgentProfileRecord.id).where(AgentProfileRecord.provider_id == provider_id))
        )
        profile_ids.update(
            session.scalars(select(ConversationRecord.profile_id).where(ConversationRecord.provider_id == provider_id))
        )
        session.execute(
            update(AgentProfileRecord)
            .where(AgentProfileRecord.provider_id == provider_id)
            .values(
                provider_id=None,
                thinking=None,
                reasoning_level=None,
                runtime_revision=AgentProfileRecord.runtime_revision + 1,
                updated_at=iso_now(),
            )
        )
        session.execute(
            update(ConversationRecord)
            .where(ConversationRecord.provider_id == provider_id)
            .values(provider_id=None, model=None, thinking=None, reasoning_level=None, updated_at=iso_now())
        )
        return profile_ids

    def active_profile_ids(self, profile_ids: set[str] | None = None) -> set[str]:
        with self.sessions() as session:
            query = (
                select(ConversationRecord.profile_id)
                .join(RunRecord, RunRecord.conversation_id == ConversationRecord.id)
                .where(RunRecord.status.in_(ACTIVE_STATUSES))
            )
            if profile_ids is not None:
                query = query.where(ConversationRecord.profile_id.in_(profile_ids))
            return set(session.scalars(query))

    def bump_runtime_revisions(self, profile_ids: set[str]) -> None:
        if not profile_ids:
            return
        with self.sessions.begin() as session:
            profiles = list(session.scalars(select(AgentProfileRecord).where(AgentProfileRecord.id.in_(profile_ids))))
            for profile in profiles:
                profile.runtime_revision = (profile.runtime_revision or 1) + 1

    def transition(
        self,
        run_id: str,
        expected: str | tuple[str, ...] | list[str] | set[str],
        target: str,
        error: str | None = None,
    ) -> RunRecord:
        """以 expected 为比较条件原子推进状态，非法迁移或终态覆盖抛 Conflict。"""
        if target not in RUN_STATUSES:
            raise ValueError(f"未知 Run 状态: {target}")
        expected_statuses = {expected} if isinstance(expected, str) else set(expected)
        allowed_sources = {status for status in expected_statuses if target in RUN_TRANSITIONS.get(status, frozenset())}
        with self.sessions.begin() as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            if run.status == target:
                # 重复取消/重复终态回调是幂等 no-op，不制造第二个终态事件。
                return run
            updated = session.execute(
                update(RunRecord)
                .where(RunRecord.id == run_id, RunRecord.status.in_(allowed_sources))
                .values(status=target, error=error, updated_at=iso_now())
                .execution_options(synchronize_session=False)
            )
            if updated.rowcount == 1:
                session.refresh(run)
                return run
            session.refresh(run)
            if run.status == target:
                return run
            current = run.status
            raise ConflictError(
                "run_status_conflict",
                f"Run 状态不能从 {current} 迁移到 {target}",
            )

    def set_run_status(self, run_id: str, status: str, error: str | None = None) -> RunRecord:
        """兼容入口；所有状态写入仍经过条件迁移，不能再无条件覆盖。"""
        return self.transition(run_id, RUN_STATUSES, status, error)

    def append_event(self, run_id: str, event_type: str, payload: dict, durable: bool = True) -> tuple[int, str, str]:
        """序号分配、Run.seq 与持久事件在同一事务内提交，失败不留下序号洞。"""
        with self.sessions.begin() as session:
            row = session.execute(
                update(RunRecord)
                .where(RunRecord.id == run_id)
                .values(seq=RunRecord.seq + 1, updated_at=iso_now())
                .returning(RunRecord.seq, RunRecord.conversation_id, RunRecord.operation_id)
            ).one_or_none()
            if row is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            seq, conversation_id, operation_id = row
            if durable:
                session.add(
                    RunEventRecord(
                        run_id=run_id,
                        seq=seq,
                        conversation_id=conversation_id,
                        operation_id=operation_id,
                        type=event_type,
                        payload=payload,
                    )
                )
                session.flush()
            return seq, conversation_id, operation_id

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
        *,
        root_kind: str = "agent_home",
        content_hash: str | None = None,
    ) -> ArtifactRecord:
        with self.sessions.begin() as session:
            artifact = ArtifactRecord(
                profile_id=profile_id,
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

    def record_usage(self, run_id: str, usage: dict, call_id: str | None = None) -> RunRecord:
        """把真实 usage 桶累加到 Run；无 usage 时保持 NULL，不用 0 冒充未知。"""
        with self.sessions.begin() as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            current = dict(run.usage or {})
            call_ids = list(current.get("call_ids") or [])
            if call_id:
                if call_id in call_ids:
                    return run
                call_ids.append(call_id)
            for key in (
                "input_tokens",
                "uncached_input_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
                "output_tokens",
                "reasoning_tokens",
                "total_tokens",
            ):
                value = usage.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    current[key] = int(current.get(key, 0)) + value
            current["calls"] = int(current.get("calls", 0)) + 1
            if call_ids:
                current["call_ids"] = call_ids[-128:]
            run.usage = current
            run.updated_at = iso_now()
            return run

    @staticmethod
    def approval_action_hash(
        run_id: str,
        interrupt_id: str,
        action_payload: dict,
        config_hash: str,
        runtime_revision: int,
    ) -> str:
        return hash_action(run_id, interrupt_id, action_payload, config_hash, runtime_revision)

    @staticmethod
    def approval_payload(record: ApprovalRecord) -> dict:
        return public_approval(record)

    def create_pending_approval(self, run: RunRecord, event: dict) -> dict:
        """写入 pending Approval 并把 Run 原子地置为等待审批。"""
        normalized = normalize_hitl_event(event, fallback_id=run.id)
        interrupt_id = normalized["approval_id"]
        action_payload = normalized["action_payload"]
        action = normalized["tool_name"]
        title = normalized["title"]
        description = normalized["description"]
        action_hash = self.approval_action_hash(
            run.id,
            interrupt_id,
            action_payload,
            run.config_hash,
            run.runtime_revision,
        )
        now = iso_now()
        with self.sessions.begin() as session:
            current = session.get(RunRecord, run.id)
            if current is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            existing = session.scalar(
                select(ApprovalRecord).where(
                    ApprovalRecord.run_id == run.id,
                    ApprovalRecord.interrupt_id == interrupt_id,
                )
            )
            if existing is not None:
                raise WorkbenchError("approval_already_exists", "该中断已有审批记录")
            if current.status not in ("pending", "running"):
                raise ConflictError(
                    "run_status_conflict",
                    f"Run 状态不能从 {current.status} 迁移到 waiting_for_approval",
                )
            record = ApprovalRecord(
                run_id=run.id,
                conversation_id=run.conversation_id,
                interrupt_id=interrupt_id,
                kind=normalized["kind"],
                decision_kind=normalized["kind"],
                status="pending",
                title=title,
                description=description,
                action=action,
                action_hash=action_hash,
                action_payload=action_payload,
                risk=normalized["risk"],
                runtime_revision=run.runtime_revision,
                allowed_decisions=normalized["allowed_decisions"],
                config_hash=run.config_hash,
                expires_at=approval_expiry(),
                created_at=now,
                updated_at=now,
            )
            session.add(record)
            current.status = "waiting_for_approval"
            current.updated_at = now
            session.flush()
            return self.approval_payload(record)

    def approval_for_interrupt(self, run_id: str, interrupt_id: str) -> ApprovalRecord | None:
        with self.sessions() as session:
            return session.scalar(
                select(ApprovalRecord).where(
                    ApprovalRecord.run_id == run_id,
                    ApprovalRecord.interrupt_id == interrupt_id,
                )
            )

    def pending_approval(self, run_id: str) -> ApprovalRecord | None:
        with self.sessions() as session:
            return session.scalar(
                select(ApprovalRecord)
                .where(ApprovalRecord.run_id == run_id, ApprovalRecord.status == "pending")
                .order_by(desc(ApprovalRecord.created_at))
            )

    def pending_approval_payload(self, run_id: str) -> dict | None:
        record = self.pending_approval(run_id)
        return self.approval_payload(record) if record is not None else None

    def claim_approval(
        self,
        run_id: str,
        decision: str,
        *,
        answer: str | None = None,
        expected_action_hash: str | None = None,
        expected_interrupt_id: str | None = None,
    ) -> str:
        """一次性领取 pending Approval；哈希、配置、修订、过期任一不符即拒绝。"""
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat()
        with self.sessions.begin() as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise WorkbenchError("run_not_found", "Run 不存在", 404)
            record = session.scalar(
                select(ApprovalRecord)
                .where(ApprovalRecord.run_id == run_id, ApprovalRecord.status == "pending")
                .order_by(desc(ApprovalRecord.created_at))
            )
            if run.status != "waiting_for_approval" or record is None:
                raise WorkbenchError("approval_not_pending", "Run 当前没有待处理审批")
            if expected_interrupt_id and expected_interrupt_id != record.interrupt_id:
                raise WorkbenchError("approval_target_mismatch", "审批中断与当前请求不一致")
            if record.config_hash != run.config_hash:
                raise WorkbenchError("approval_config_changed", "Run 配置已变化，审批不能恢复")
            if int(record.runtime_revision or 1) != int(run.runtime_revision or 1):
                raise WorkbenchError("approval_revision_changed", "Run 版本已变化，审批不能恢复")
            stored_hash = self.approval_action_hash(
                run.id,
                record.interrupt_id,
                record.action_payload or {},
                record.config_hash,
                record.runtime_revision,
            )
            if stored_hash != record.action_hash:
                raise WorkbenchError("approval_hash_mismatch", "审批动作快照已被篡改")
            if expected_action_hash and expected_action_hash != record.action_hash:
                raise WorkbenchError("approval_hash_mismatch", "审批动作摘要不匹配")
            if record.expires_at and datetime.fromisoformat(record.expires_at) <= now_dt:
                session.execute(
                    update(ApprovalRecord)
                    .where(ApprovalRecord.id == record.id, ApprovalRecord.status == "pending")
                    .values(
                        status="expired",
                        resolved_at=now,
                        updated_at=now,
                        error_code="approval_expired",
                    )
                    .execution_options(synchronize_session=False)
                )
            else:
                self._claim_record(session, record, decision, answer, now)
                return record.interrupt_id
        raise WorkbenchError("approval_expired", "审批已过期，不能恢复")

    def _claim_record(self, session, record: ApprovalRecord, decision: str, answer: str | None, now: str) -> None:
        if decision not in (record.allowed_decisions or []):
            raise WorkbenchError("approval_decision_invalid", "审批决策不在允许范围内")
        response = {"decision": decision, "claimed_at": now}
        if decision == "respond":
            if not isinstance(answer, str) or not answer.strip():
                raise WorkbenchError("approval_answer_invalid", "回答不能为空")
            response["answer_chars"] = len(answer)
        result = session.execute(
            update(ApprovalRecord)
            .where(ApprovalRecord.id == record.id, ApprovalRecord.status == "pending")
            .values(status="responding", response=response, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise WorkbenchError("approval_consumed", "审批已被领取")

    def claimed_resume(self, run_id: str) -> dict:
        """读取本次已领取审批的恢复元数据；不向外部返回用户回答正文。"""
        with self.sessions() as session:
            record = session.scalar(
                select(ApprovalRecord)
                .where(ApprovalRecord.run_id == run_id, ApprovalRecord.status.in_(("responding", "resolved")))
                .order_by(desc(ApprovalRecord.updated_at))
            )
            if record is None or not isinstance(record.response, dict):
                raise WorkbenchError("approval_not_pending", "Run 当前没有已领取审批")
            payload = record.action_payload or {}
            count = payload.get("action_request_count")
            legacy = payload.get("action_requests")
            if not isinstance(count, int):
                count = len(legacy) if isinstance(legacy, list) else 1
            return {
                "decision": str(record.response.get("decision") or "reject"),
                "answer": None,
                "action_requests": max(1, count),
            }

    def resolve_approval(self, run_id: str, success: bool) -> None:
        now = iso_now()
        with self.sessions.begin() as session:
            session.execute(
                update(ApprovalRecord)
                .where(ApprovalRecord.run_id == run_id, ApprovalRecord.status == "responding")
                .values(
                    status="resolved" if success else "failed",
                    resolved_at=now,
                    updated_at=now,
                    error_code=None if success else "run_failed",
                )
                .execution_options(synchronize_session=False)
            )

    def cancel_pending_approvals(self, run_id: str) -> None:
        now = iso_now()
        with self.sessions.begin() as session:
            session.execute(
                update(ApprovalRecord)
                .where(
                    ApprovalRecord.run_id == run_id,
                    ApprovalRecord.status.in_(("pending", "responding")),
                )
                .values(status="cancelled", resolved_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )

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
                    .order_by(desc(RunRecord.created_at), desc(RunRecord.id))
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
            projection = project_conversation_run_status(run.status for run in runs)
            conversation._active_run_status = projection.active_run_status
            conversation._latest_run_status = projection.latest_run_status
            conversation._pending_approval_kind = None
            if projection.active_run_status == "waiting_for_approval":
                conversation._pending_approval_kind = session.scalar(
                    select(ApprovalRecord.kind)
                    .where(
                        ApprovalRecord.conversation_id == conversation_id,
                        ApprovalRecord.status == "pending",
                    )
                    .order_by(desc(ApprovalRecord.created_at))
                    .limit(1)
                )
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
        now = iso_now()
        with self.sessions.begin() as session:
            runs = list(session.scalars(select(RunRecord).where(RunRecord.status.in_(ACTIVE_STATUSES))))
            for run in runs:
                if "interrupted" not in RUN_TRANSITIONS[run.status]:
                    raise ConflictError(
                        "run_status_conflict",
                        f"Run 状态不能从 {run.status} 迁移到 interrupted",
                    )
                run.status = "interrupted"
                run.error = "后端重启，运行已中断"
                run.updated_at = now
            session.execute(
                update(ApprovalRecord)
                .where(ApprovalRecord.status.in_(("pending", "responding")))
                .values(status="cancelled", resolved_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )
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
