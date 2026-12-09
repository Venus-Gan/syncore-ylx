from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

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
    WorkspaceRuntimeConfigRecord,
    iso_now,
    new_id,
)
from domain.execution import (
    ACTIVE_STATUSES,
    DEFAULT_RUN_STATUS,
    RUN_STATUSES,
    RUN_TRANSITIONS,
    TERMINAL_STATUSES,
    run_transition_sources,
)
from errors import ConflictError, WorkbenchError
from persistence.repositories.approval import ApprovalRepository
from persistence.repositories.artifact import ArtifactRepository
from persistence.repositories.conversation import ConversationRepository
from persistence.repositories.expert import ExpertRepository
from persistence.repositories.ownership import profile_ownership
from persistence.repositories.run import (
    ConversationRunStatus,
    EventRepository,
    RunRepository,
    project_conversation_run_status,
)
from persistence.repositories.workspace import WorkspaceRepository
from persistence.runtime_identity import (
    RuntimeIdentity,
    ensure_workspace_runtime_config,
    resolve_runtime_identity,
)
from sqlite_config import install_sqlite_pragmas, sqlite_connect_args

__all__ = [
    "ACTIVE_STATUSES",
    "DEFAULT_PROFILE_NAME",
    "DEFAULT_PROFILE_PROMPT",
    "DEFAULT_RUN_STATUS",
    "RUN_STATUSES",
    "RUN_TRANSITIONS",
    "TERMINAL_STATUSES",
    "ConversationRunStatus",
    "WorkbenchError",
    "ensure_workspace_runtime_config",
    "WorkbenchStore",
    "project_conversation_run_status",
    "run_transition_sources",
]

DEFAULT_PROFILE_NAME = "Syncore Studio"
DEFAULT_PROFILE_PROMPT = (
    "你是 syncore 工作台中的本地 Agent。回答清晰、真诚，需要展示数据时使用受信 A2UI 表格；写入文件前必须请求用户审批。"
)


class WorkbenchStore:
    """迁移兼容 facade：公开方法与事务语义稳定，持久化按聚合委托内部 repository。"""

    def __init__(self, database_url: str, data_dir: Path | None = None):
        self.engine = create_engine(database_url, connect_args=sqlite_connect_args(database_url))
        install_sqlite_pragmas(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.data_dir = (data_dir or Path.cwd()).expanduser().resolve()
        # 直接构造 Store（未声明数据根）的兼容路径继续使用旧 Home；Host 启动显式传入数据根。
        self._runtime_data_dir = self.data_dir if data_dir is not None else None
        self._workspaces = WorkspaceRepository()
        self._experts = ExpertRepository()
        self._conversations = ConversationRepository()
        self._runs = RunRepository()
        self._events = EventRepository()
        self._approvals = ApprovalRepository()
        self._artifacts = ArtifactRepository()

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
        with self.sessions.begin() as session:
            return self._workspaces.ensure(session, candidate, name, kind)

    def ensure_bootstrap(
        self,
        model: str,
        workspace_root: Path,
        workspace_name: str = "默认工作区",
    ) -> tuple[AgentProfileRecord, ConversationRecord]:
        current = self.ensure_workspace(workspace_root, workspace_name)
        with self.sessions.begin() as session:
            workspaces = self._workspaces.latest_active(session)
            for workspace in workspaces:
                profile = self._workspaces.default_profile(session, workspace.id)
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
                # 过渡镜像：旧 Profile 仍是写入口，但 default Run 已按 WRC 解析；
                # 05 切换写路径后删除这里和 update_profile 的同步。
                self._workspaces.ensure_default_runtime_config(session, profile, data_dir=self._runtime_data_dir)

            current = session.get(WorkspaceRecord, current.id)
            if current is None or current.archived_at is not None:
                current = workspaces[0] if workspaces else None
            if current is None:
                raise WorkbenchError("workspace_not_found", "当前没有活跃 Workspace", 404)
            profile = self._workspaces.default_profile(session, current.id)
            if profile is None:
                raise WorkbenchError("profile_not_found", "当前 Workspace 没有默认专家", 500)
            conversation = self._conversations.default_for_workspace(session, current.id)
            if conversation is None:
                conversation = self._conversations.create(session, profile.id, "探索 Agent 工作台")
            return profile, conversation

    def ensure_default(self, model: str, workspace: Path) -> tuple[AgentProfileRecord, ConversationRecord]:
        return self.ensure_bootstrap(model, workspace)

    def list_workspaces(self, archived: bool = False) -> list[WorkspaceRecord]:
        with self.sessions() as session:
            return self._workspaces.list(session, archived)

    def get_workspace(self, workspace_id: str) -> WorkspaceRecord:
        with self.sessions() as session:
            return self._workspaces.get(session, workspace_id)

    def get_workspace_runtime_config(self, workspace_id: str) -> WorkspaceRuntimeConfigRecord:
        with self.sessions() as session:
            workspace = self._workspaces.get(session, workspace_id)
            if workspace.archived_at is not None:
                raise ConflictError("workspace_archived", "已归档的工作区不能读取运行配置，请先恢复")
            return self._workspaces.get_runtime_config(session, workspace_id)

    def update_workspace_runtime_config(
        self,
        workspace_id: str,
        *,
        prompt: str | None,
        provider_id: str | None,
        provider_id_set: bool,
        model: str | None,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
        expected_revision: int | None,
    ) -> WorkspaceRuntimeConfigRecord:
        with self.sessions.begin() as session:
            workspace = self._workspaces.get(session, workspace_id)
            if workspace.archived_at is not None:
                raise ConflictError("workspace_archived", "已归档的工作区不能修改运行配置，请先恢复")
            config = self._workspaces.get_runtime_config(session, workspace_id)
            if expected_revision is not None and config.runtime_revision != expected_revision:
                raise ConflictError("runtime_config_conflict", "Workspace 运行配置已被其他请求修改，请刷新后重试")

            material_change = False
            if prompt is not None and prompt != config.prompt:
                config.prompt = prompt
                material_change = True
            if provider_id_set and provider_id != config.provider_id:
                config.provider_id = provider_id
                material_change = True
            if model is not None and model != config.model:
                config.model = model
                material_change = True
            if thinking_set and thinking != config.thinking:
                config.thinking = thinking
                material_change = True
            if reasoning_level_set and reasoning_level != config.reasoning_level:
                config.reasoning_level = reasoning_level
                material_change = True

            if material_change and self._runs.has_active_for_workspace(session, workspace_id):
                raise ConflictError("runtime_config_busy", "Workspace 仍有活动 Run，不能修改运行配置")
            if material_change:
                config.runtime_revision = (config.runtime_revision or 1) + 1
                config.updated_at = iso_now()
            return config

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
            profile = self._workspaces.default_profile(session, resolved_id)
            if profile is None:
                raise WorkbenchError("profile_not_found", "Workspace 没有默认专家", 404)
            return profile

    def list_profiles(self) -> list[AgentProfileRecord]:
        with self.sessions() as session:
            return self._workspaces.list_profiles(session)

    def list_experts(self):
        with self.sessions() as session:
            return self._experts.list(session)

    def get_expert(self, expert_id: str):
        with self.sessions() as session:
            return self._experts.get(session, expert_id)

    def update_expert(
        self,
        expert_id: str,
        name: str | None,
        prompt: str | None,
        provider_id: str | None = None,
        model: str | None = None,
        provider_id_set: bool = False,
        thinking: bool | None = None,
        thinking_set: bool = False,
        reasoning_level: str | None = None,
        reasoning_level_set: bool = False,
    ):
        with self.sessions.begin() as session:
            if self._runs.has_active_for_expert(session, expert_id):
                raise ConflictError("expert_busy", "Expert 仍有活动 Run，不能更新配置")
            return self._experts.update(
                session,
                expert_id,
                name,
                prompt,
                provider_id,
                model,
                provider_id_set,
                thinking,
                thinking_set,
                reasoning_level,
                reasoning_level_set,
            )

    def list_conversations(
        self,
        workspace_id: str | None = None,
        expert_owner_id: str | None = None,
        *,
        archived: bool = False,
    ) -> list[ConversationRecord]:
        with self.sessions() as session:
            conversations = self._conversations.list_for_owner(
                session,
                workspace_id=workspace_id,
                expert_owner_id=expert_owner_id,
                archived=archived,
            )
            return self._runs.attach_conversation_statuses(session, conversations)

    def project_conversation(self, conversation: ConversationRecord) -> ConversationRecord:
        """为单个 Conversation 响应附加与列表一致的 Run 投影。"""
        with self.sessions() as session:
            return self._runs.attach_conversation_statuses(session, [conversation])[0]

    def get_profile(self, profile_id: str) -> AgentProfileRecord:
        """07 前的 Profile DTO/写路径；运行身份解析不得调用本方法。"""
        with self.sessions() as session:
            return self._workspaces.get_profile(session, profile_id)

    def get_runtime_identity(
        self,
        runtime_id: str,
        *,
        workspace_id: str | None = None,
    ) -> RuntimeIdentity:
        """从 WRC 或 Expert 解析 Run/Artifact 的内部运行身份。"""
        with self.sessions() as session:
            return resolve_runtime_identity(session, runtime_id, workspace_id=workspace_id)

    def runtime_identity_for_conversation(self, conversation: ConversationRecord) -> RuntimeIdentity:
        """按 Conversation 的真实所有权选择运行身份，不读取旧 profile_id 的 kind。"""
        with self.sessions() as session:
            if conversation.expert_owner_id is not None:
                return resolve_runtime_identity(session, conversation.expert_owner_id)
            return resolve_runtime_identity(session, conversation.profile_id, workspace_id=conversation.workspace_id)

    def get_conversation(self, conversation_id: str) -> ConversationRecord:
        with self.sessions() as session:
            return self._conversations.get(session, conversation_id)

    def get_run(self, run_id: str) -> RunRecord:
        with self.sessions() as session:
            return self._runs.get(session, run_id)

    def find_run_by_operation(self, conversation_id: str, operation_id: str) -> RunRecord | None:
        with self.sessions() as session:
            return self._runs.find_by_operation(session, conversation_id, operation_id)

    def active_run_for_conversation(self, conversation_id: str) -> RunRecord | None:
        with self.sessions() as session:
            return self._runs.active_for_conversation(session, conversation_id)

    def create_conversation(self, workspace_id: str | None, title: str) -> ConversationRecord:
        profile = self.default_profile_for_workspace(workspace_id)
        with self.sessions.begin() as session:
            return self._conversations.create(session, profile.id, title)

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
            profile = self._workspaces.get_profile(session, profile_id)
            workspace_owner, expert_owner = profile_ownership(session, profile)
            busy = (
                self._runs.has_active_for_expert(session, expert_owner)
                if expert_owner is not None
                else self._runs.has_active_for_workspace(session, workspace_owner or "")
            )
            if busy:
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
        identity = self.runtime_identity_for_conversation(conversation)
        snapshot = (
            runtime_request.run_snapshot()
            if runtime_request is not None
            else {
                "workspace_id": identity.workspace_id,
                "runtime_id": identity.runtime_id,
                "provider_id": conversation.provider_id
                if conversation.provider_id is not None
                else identity.provider_id,
                "model": conversation.model or identity.model,
                "thinking": conversation.thinking if conversation.thinking is not None else identity.thinking,
                "reasoning_level": (
                    conversation.reasoning_level
                    if conversation.reasoning_level is not None
                    else identity.reasoning_level
                ),
                "runtime_revision": identity.runtime_revision,
                "config_hash": "",
                "a2ui_enabled": identity.a2ui_enabled,
            }
        )
        try:
            with self.sessions.begin() as session:
                existing = self._runs.find_by_operation(session, conversation_id, operation_id)
                if existing:
                    original = self._conversations.user_message_for_run(session, existing.id)
                    if original and original.content != message:
                        raise WorkbenchError("operation_id_conflict", "同一 operation_id 不能用于不同消息")
                    return existing, True
                if self._runs.active_for_conversation(session, conversation_id):
                    raise WorkbenchError("run_already_active", "当前会话已有活动 Run")
                run = self._runs.create(session, conversation_id, operation_id, snapshot)
                self._conversations.add_message(session, conversation_id, run.id, "user", message)
                self._conversations.touch_for_new_run(session, conversation_id, message)
                return run, False
        except IntegrityError as exc:
            with self.sessions() as session:
                existing = self._runs.find_by_operation(session, conversation_id, operation_id)
                if existing:
                    return existing, True
            raise WorkbenchError("run_already_active", "当前会话已有活动 Run") from exc

    def profile_ids_for_provider(self, provider_id: str) -> set[str]:
        with self.sessions() as session:
            profile_ids = self._workspaces.profiles_for_provider(session, provider_id)
            profile_ids.update(self._conversations.profile_ids_for_provider(session, provider_id))
            profile_ids.update(self._runs.profile_ids_for_provider(session, provider_id))
            return profile_ids

    def provider_reference_ids(self, provider_id: str) -> set[str]:
        """删除 Provider 前检查专家、会话与历史 Run 的所有引用。"""
        with self.sessions() as session:
            references: set[str] = set()
            references.update(
                f"runtime:{value}" for value in self._workspaces.reference_ids_for_provider(session, provider_id)
            )
            references.update(
                f"conversation:{value}"
                for value in self._conversations.reference_ids_for_provider(session, provider_id)
            )
            references.update(f"run:{value}" for value in self._runs.reference_ids_for_provider(session, provider_id))
            return references

    def provider_bound_config_ids(self, provider_id: str) -> set[str]:
        """仍在 Expert Profile 或 WRC 中绑定该 Provider 的运行配置；会话级覆盖可随删除解绑。"""
        with self.sessions() as session:
            return self._workspaces.bound_config_ids_for_provider(session, provider_id)

    def provider_active_run_ids(self, provider_id: str) -> set[str]:
        """删除前只阻止仍引用该 Provider 的活动 Run。"""
        with self.sessions() as session:
            return self._runs.active_run_ids_for_provider(session, provider_id)

    def detach_provider(self, provider_id: str, session) -> set[str]:
        """解除当前绑定并返回需要失效的 Profile；历史 Run 快照保持不变。"""
        profile_ids = self._workspaces.detach_provider(session, provider_id)
        profile_ids.update(self._conversations.detach_provider(session, provider_id))
        return profile_ids

    def active_profile_ids(self, profile_ids: set[str] | None = None) -> set[str]:
        with self.sessions() as session:
            return self._runs.active_profile_ids(session, profile_ids)

    def bump_runtime_revisions(self, profile_ids: set[str]) -> None:
        if not profile_ids:
            return
        with self.sessions.begin() as session:
            self._workspaces.bump_runtime_revisions(session, profile_ids)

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
        with self.sessions.begin() as session:
            return self._runs.transition(session, run_id, expected, target, error)

    def set_run_status(self, run_id: str, status: str, error: str | None = None) -> RunRecord:
        """兼容入口；所有状态写入仍经过条件迁移，不能再无条件覆盖。"""
        return self.transition(run_id, RUN_STATUSES, status, error)

    def append_event(self, run_id: str, event_type: str, payload: dict, durable: bool = True) -> tuple[int, str, str]:
        """序号分配、Run.seq 与持久事件在同一事务内提交，失败不留下序号洞。"""
        with self.sessions.begin() as session:
            return self._events.append(session, run_id, event_type, payload, durable)

    def complete_message(self, run: RunRecord, content: str) -> MessageRecord:
        with self.sessions.begin() as session:
            return self._conversations.add_message(session, run.conversation_id, run.id, "assistant", content)

    def save_a2ui(self, run: RunRecord, surface_id: str, payload: dict) -> A2UIMessageRecord:
        with self.sessions.begin() as session:
            return self._conversations.add_a2ui(session, run.conversation_id, run.id, surface_id, payload)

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
            return self._artifacts.save(
                session,
                run,
                profile_id,
                name,
                relative_path,
                content_type,
                size,
                root_kind=root_kind,
                content_hash=content_hash,
            )

    def record_usage(self, run_id: str, usage: dict, call_id: str | None = None) -> RunRecord:
        """把真实 usage 桶累加到 Run；无 usage 时保持 NULL，不用 0 冒充未知。"""
        with self.sessions.begin() as session:
            return self._runs.record_usage(session, run_id, usage, call_id)

    @staticmethod
    def approval_action_hash(
        run_id: str,
        interrupt_id: str,
        action_payload: dict,
        config_hash: str,
        runtime_revision: int,
    ) -> str:
        return ApprovalRepository.action_hash(run_id, interrupt_id, action_payload, config_hash, runtime_revision)

    @staticmethod
    def approval_payload(record: ApprovalRecord) -> dict:
        return ApprovalRepository.public_payload(record)

    def create_pending_approval(self, run: RunRecord, event: dict) -> dict:
        """写入 pending Approval 并把 Run 原子地置为等待审批。"""
        with self.sessions.begin() as session:
            return self._approvals.create_pending(session, run, event)

    def approval_for_interrupt(self, run_id: str, interrupt_id: str) -> ApprovalRecord | None:
        with self.sessions() as session:
            return self._approvals.for_interrupt(session, run_id, interrupt_id)

    def pending_approval(self, run_id: str) -> ApprovalRecord | None:
        with self.sessions() as session:
            return self._approvals.pending(session, run_id)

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
        with self.sessions.begin() as session:
            interrupt_id = self._approvals.claim(
                session,
                run_id,
                decision,
                answer=answer,
                expected_action_hash=expected_action_hash,
                expected_interrupt_id=expected_interrupt_id,
            )
        if interrupt_id is None:
            raise WorkbenchError("approval_expired", "审批已过期，不能恢复")
        return interrupt_id

    def claimed_resume(self, run_id: str) -> dict:
        """读取本次已领取审批的恢复元数据；不向外部返回用户回答正文。"""
        with self.sessions() as session:
            return self._approvals.claimed_resume(session, run_id)

    def resolve_approval(self, run_id: str, success: bool) -> None:
        with self.sessions.begin() as session:
            self._approvals.resolve(session, run_id, success)

    def cancel_pending_approvals(self, run_id: str) -> None:
        with self.sessions.begin() as session:
            self._approvals.cancel_pending(session, run_id)

    def snapshot(self, conversation_id: str) -> dict:
        with self.sessions() as session:
            conversation = self._conversations.get(session, conversation_id)
            owner = self.runtime_identity_for_conversation(conversation)
            runs = self._runs.list_for_conversation(session, conversation_id)
            messages = self._conversations.messages(session, conversation_id)
            a2ui = self._conversations.a2ui_messages(session, conversation_id)
            artifacts = self._artifacts.list_for_owner(
                session,
                workspace_id=conversation.workspace_id,
                expert_owner_id=conversation.expert_owner_id,
            )
            active = next((run for run in runs if run.status in ACTIVE_STATUSES), None)
            focus = active or (runs[0] if runs else None)
            projection = project_conversation_run_status(run.status for run in runs)
            conversation._active_run_status = projection.active_run_status
            conversation._latest_run_status = projection.latest_run_status
            conversation._pending_approval_kind = None
            if projection.active_run_status == "waiting_for_approval":
                conversation._pending_approval_kind = self._approvals.latest_pending_kind(session, conversation_id)
            return {
                "owner": {
                    "kind": owner.kind,
                    "workspace_id": conversation.workspace_id,
                    "expert_owner_id": conversation.expert_owner_id,
                    "name": owner.name,
                    "model": owner.model,
                    "provider_id": owner.provider_id,
                    "thinking": owner.thinking,
                    "reasoning_level": owner.reasoning_level,
                    "runtime_revision": owner.runtime_revision,
                },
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
            runs = self._runs.interrupt_active(session)
            self._approvals.cancel_all_active(session)
            return len(runs)

    def durable_events(self, run_id: str, after: int) -> Iterable[RunEventRecord]:
        with self.sessions() as session:
            return self._events.durable(session, run_id, after)
