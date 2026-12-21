from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker, undefer

from db_models import (
    A2UIMessageRecord,
    AgentInvocationRecord,
    ApprovalRecord,
    ArtifactRecord,
    Base,
    ConversationRecord,
    ExpertRecord,
    MessageRecord,
    QueuedInputRecord,
    RunAttemptRecord,
    RunEventRecord,
    RunRecord,
    WorkspaceExpertRecord,
    WorkspaceRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
    new_id,
)
from domain.conversation_composition import composition_participant_ids, composition_primary_id
from domain.conversation_inputs import (
    QUEUE_ADMISSION_STATUSES,
    STEER_UNAVAILABLE,
    CompletedAttempt,
    ConfirmInput,
    ConversationInputCommand,
    RunControlCommand,
)
from domain.execution import (
    ACTIVE_STATUSES,
    DEFAULT_RUN_STATUS,
    RUN_STATUSES,
    RUN_TRANSITIONS,
    TERMINAL_STATUSES,
    ExecutionRequest,
    ExecutionSnapshot,
    ProcessResult,
    run_transition_sources,
)
from domain.execution_events import check_execution_event, check_execution_ids
from domain.ownership import RuntimeScope, WorkspaceExpertExecution
from domain.policy import HITL_TOOL_NAMES, ExecutionLimits, SandboxPolicy, policy_hash, workspace_sandbox_policy
from domain.run_attempts import (
    ACTIVE_INVOCATION_STATUSES,
    RUN_REOPEN_SOURCES,
    TERMINAL_INVOCATION_STATUSES,
    AdmittedRun,
    Checkpoint,
    ClaimedResume,
    CommittedApproval,
    CommittedTerminal,
    ModelSelection,
    aggregate_run_status,
)
from domain.run_composition import (
    CompositionParticipant,
    RunComposition,
    validate_composition_participants,
)
from domain.shell import (
    SHELL_TOOL_NAME,
    ShellApprovalError,
    ShellApprovalRequest,
    ShellToolContext,
    ShellToolRequest,
    shell_command_summary,
    standing_action_hash,
)
from domain.side_effect import (
    FileRelease,
    SideEffectError,
    SideEffectResult,
    SideEffectSettlement,
    file_arguments_hash,
    side_effect_id,
    terminal_side_effect_outcome,
    tool_result_unknown,
)
from domain.toolchain import ToolchainGrant, ToolchainUnavailable
from errors import ConflictError, NotFoundError, ValidationError, WorkbenchError
from persistence.repositories.approval import ApprovalRepository
from persistence.repositories.artifact import ArtifactRepository
from persistence.repositories.attempt import AttemptRepository
from persistence.repositories.conversation import ConversationRepository
from persistence.repositories.expert import ExpertRepository
from persistence.repositories.run import (
    ConversationRunStatus,
    EventRepository,
    RunRepository,
    project_conversation_run_status,
)
from persistence.repositories.run_budget import RunBudget, budget_snapshot
from persistence.repositories.shell_approval import ShellApprovalRepository
from persistence.repositories.side_effect import SideEffectRepository
from persistence.repositories.workspace import WorkspaceRepository
from persistence.runtime_identity import (
    RuntimeIdentity,
    ensure_workspace_runtime_config,
    resolve_runtime_identity,
    workspace_expert_config,
)
from sqlite_config import install_sqlite_pragmas, sqlite_connect_args

__all__ = [
    "ACTIVE_STATUSES",
    "DEFAULT_WORKSPACE_AGENT_NAME",
    "DEFAULT_WORKSPACE_AGENT_PROMPT",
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

_RUN_SNAPSHOT_FIELDS = (
    "workspace_id",
    "runtime_id",
    "provider_id",
    "model",
    "thinking",
    "reasoning_level",
    "runtime_revision",
    "config_hash",
    "a2ui_enabled",
    "scope_kind",
    "scope_id",
)

DEFAULT_WORKSPACE_AGENT_NAME = "Syncore Studio"
DEFAULT_WORKSPACE_AGENT_PROMPT = (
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
        self._attempts = AttemptRepository()
        self._events = EventRepository()
        self._approvals = ApprovalRepository()
        self._shell_approvals = ShellApprovalRepository()
        self._side_effects = SideEffectRepository()
        self._artifacts = ArtifactRepository()

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)
        # next_composition 只在 Alembic 0022 中存在；测试用的 create_all 需补列，
        # 但 ORM 不映射它，以保持 0017/0018 旧 schema 的只读兼容。
        with self.engine.begin() as connection:
            columns = {item["name"] for item in inspect(connection).get_columns("conversations")}
            if "next_composition" not in columns:
                connection.exec_driver_sql("ALTER TABLE conversations ADD COLUMN next_composition JSON")
            # 0027 的组合投影不映射为 ORM 列，兼容 0017/0018 只读 schema；测试用
            # create_all 仍需提供真实列，避免 Run 创建丢失组合事实。
            for table in ("runs", "execution_snapshots"):
                columns = {item["name"] for item in inspect(connection).get_columns(table)}
                if "composition_json" not in columns:
                    connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN composition_json JSON")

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
    ) -> tuple[WorkspaceRuntimeConfigRecord, ConversationRecord]:
        current = self.ensure_workspace(workspace_root, workspace_name)
        runtime_data_dir = self._runtime_data_dir or self.data_dir
        with self.sessions.begin() as session:
            workspaces = self._workspaces.latest_active(session)
            for workspace in workspaces:
                self._workspaces.ensure_default_runtime_config(
                    session,
                    workspace,
                    data_dir=runtime_data_dir,
                    name=DEFAULT_WORKSPACE_AGENT_NAME,
                    model=model,
                    prompt=DEFAULT_WORKSPACE_AGENT_PROMPT,
                )

            current = session.get(WorkspaceRecord, current.id)
            if current is None or current.archived_at is not None:
                current = workspaces[0] if workspaces else None
            if current is None:
                raise WorkbenchError("workspace_not_found", "当前没有活跃 Workspace", 404)
            config = self._workspaces.get_runtime_config(session, current.id)
            conversation = self._conversations.default_for_workspace(session, current.id)
            if conversation is None:
                conversation = self._conversations.create(
                    session,
                    workspace_id=current.id,
                    expert_owner_id=None,
                    title="探索 Agent 工作台",
                )
            return config, conversation

    def ensure_default(self, model: str, workspace: Path) -> tuple[WorkspaceRuntimeConfigRecord, ConversationRecord]:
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

    def runtime_config_for_workspace(self, workspace_id: str | None) -> WorkspaceRuntimeConfigRecord:
        """读取普通 Workspace 的唯一运行配置；用于默认会话创建。"""
        resolved_id = workspace_id or self.current_workspace_id()
        workspace = self.get_workspace(resolved_id)
        if workspace.archived_at is not None:
            raise ConflictError("workspace_archived", "已归档的工作区不能创建会话，请先恢复")
        with self.sessions() as session:
            return self._workspaces.get_runtime_config(session, resolved_id)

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
        description: str | None = None,
        description_set: bool = False,
        prompt: str | None = None,
        provider_id: str | None = None,
        model: str | None = None,
        provider_id_set: bool = False,
        thinking: bool | None = None,
        thinking_set: bool = False,
        reasoning_level: str | None = None,
        reasoning_level_set: bool = False,
    ):
        with self.sessions.begin() as session:
            current = self._experts.get(session, expert_id)
            material_change = (
                (prompt is not None and prompt != current.prompt)
                or (provider_id_set and provider_id != current.provider_id)
                or (model is not None and model != current.model)
                or (thinking_set and thinking != current.thinking)
                or (reasoning_level_set and reasoning_level != current.reasoning_level)
            )
            if material_change and self._runs.has_active_for_expert(session, expert_id):
                raise ConflictError("expert_busy", "Expert 仍有活动 Run，不能修改执行配置")
            return self._experts.update(
                session,
                expert_id,
                name,
                description,
                description_set,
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
            self._conversations.attach_participants(session, conversations)
            return self._runs.attach_conversation_statuses(session, conversations)

    def project_conversation(self, conversation: ConversationRecord) -> ConversationRecord:
        """为单个 Conversation 响应附加与列表一致的 Run 投影。"""
        with self.sessions() as session:
            self._conversations.attach_participants(session, [conversation])
            return self._runs.attach_conversation_statuses(session, [conversation])[0]

    def get_runtime_identity(
        self,
        runtime_id: str,
        *,
        scope_kind: str,
        scope_id: str | None = None,
        workspace_id: str | None = None,
    ) -> RuntimeIdentity:
        """按显式 scope 解析 Run/Artifact 的内部运行身份。"""
        with self.sessions() as session:
            return resolve_runtime_identity(
                session,
                runtime_id,
                scope_kind=scope_kind,
                scope_id=scope_id,
                workspace_id=workspace_id,
            )

    def _conversation_owner_identity(self, session, conversation: ConversationRecord) -> RuntimeIdentity:
        if conversation.expert_owner_id is not None:
            return resolve_runtime_identity(
                session,
                conversation.expert_owner_id,
                scope_kind="expert",
                scope_id=conversation.expert_owner_id,
            )
        if conversation.workspace_id is None:
            raise WorkbenchError("conversation_owner_invalid", "Conversation 没有运行身份所有者", 500)
        config = self._workspaces.get_runtime_config(session, conversation.workspace_id)
        return resolve_runtime_identity(
            session,
            config.runtime_id,
            scope_kind="workspace",
            scope_id=conversation.workspace_id,
            workspace_id=conversation.workspace_id,
        )

    def conversation_owner_identity(self, conversation: ConversationRecord) -> RuntimeIdentity:
        """Conversation 所有权身份；不受下一轮主执行者切换影响。"""
        with self.sessions() as session:
            return self._conversation_owner_identity(session, conversation)

    def resolve_run_composition(
        self,
        conversation: ConversationRecord,
    ) -> tuple[RunComposition, RuntimeIdentity]:
        """在单一读取窗口内把草稿与参与者 roster 冻结为请求级组合。"""

        with self.sessions() as session:
            current = self._conversations.get(session, conversation.id)
            return self._resolve_composition(session, current)

    def _resolve_composition(self, session, current) -> tuple[RunComposition, RuntimeIdentity]:
        self._conversations.attach_participants(session, [current])
        draft = getattr(current, "_next_composition", None)
        participant_ids = composition_participant_ids(draft)
        primary_id = composition_primary_id(draft)
        if current.expert_owner_id is not None or current.workspace_id is None:
            identity = self._conversation_owner_identity(session, current)
        elif primary_id is not None:
            identity = resolve_runtime_identity(
                session,
                primary_id,
                scope_kind="workspace_expert",
                scope_id=primary_id,
                workspace_id=current.workspace_id,
            )
        else:
            identity = self._conversation_owner_identity(session, current)
        roster: list[CompositionParticipant] = []
        for participant in getattr(current, "_participants", []):
            roster.append(
                CompositionParticipant(
                    workspace_expert_id=participant.workspace_expert_id,
                    workspace_id=str(participant._workspace_id),
                    instance_archived=participant._workspace_expert_archived_at is not None,
                    expert_archived=participant._expert_archived_at is not None,
                )
            )
        composition = RunComposition.create(
            primary_kind=identity.scope_kind,
            primary_id=identity.scope_id,
            participant_workspace_expert_ids=participant_ids,
            requested_revision=max(1, int(identity.runtime_revision or 1)),
            created_at=iso_now(),
        )
        try:
            validate_composition_participants(
                composition,
                workspace_id=str(identity.workspace_id),
                roster=roster,
            )
        except ValueError as exc:
            message = str(exc)
            if "没有加入" in message or "不属于同一" in message:
                raise ConflictError("next_composition_invalid", message) from exc
            if "实例已归档" in message:
                raise ConflictError("workspace_expert_archived", message) from exc
            if "Expert 已归档" in message:
                raise ConflictError("expert_archived", message) from exc
            raise
        return composition, identity

    def runtime_identity_for_conversation(self, conversation: ConversationRecord) -> RuntimeIdentity:
        """按 Conversation 所有权与下一轮草稿选择当前请求级运行身份。"""
        with self.sessions() as session:
            if conversation.expert_owner_id is not None or conversation.workspace_id is None:
                return self._conversation_owner_identity(session, conversation)
            self._conversations.attach_participants(session, [conversation])
            primary = composition_primary_id(getattr(conversation, "_next_composition", None))
            if primary is not None:
                return resolve_runtime_identity(
                    session,
                    primary,
                    scope_kind="workspace_expert",
                    scope_id=primary,
                    workspace_id=conversation.workspace_id,
                )
            return self._conversation_owner_identity(session, conversation)

    def get_conversation(self, conversation_id: str) -> ConversationRecord:
        with self.sessions() as session:
            return self._conversations.get(session, conversation_id)

    def get_run(self, run_id: str) -> RunRecord:
        with self.sessions() as session:
            return self._runs.get(session, run_id)

    def get_run_with_attempts(self, run_id: str) -> RunRecord:
        with self.sessions() as session:
            run = self._runs.get(session, run_id)
            return self._attempts.attach(session, [run])[0]

    def attempts_for_run(self, run_id: str) -> list[RunAttemptRecord]:
        with self.sessions() as session:
            self._runs.get(session, run_id)
            return self._attempts.for_run(session, run_id)

    def active_attempt_for_run(self, run_id: str) -> RunAttemptRecord | None:
        with self.sessions() as session:
            return self._attempts.active(session, run_id)

    def _require_active_attempt(self, session, run_id: str, attempt_id: str) -> RunAttemptRecord:
        attempt = self._attempts.active(session, run_id)
        if attempt is None or attempt.id != attempt_id:
            raise ConflictError("execution_identity_stale", "写入不属于当前活动 Attempt")
        return attempt

    def _require_accepting_calls(self, session, run_id: str) -> RunRecord:
        run = self._runs.get(session, run_id)
        if run.status not in ("pending", "running"):
            raise ConflictError("execution_identity_stale", "当前 Run 已停止接收新调用")
        return run

    def has_active_execution_for_workspace_expert(self, workspace_expert_id: str) -> bool:
        """持久活动 Attempt/Invocation 是否占用该实例；配置变更不靠进程内锁判定。"""
        with self.sessions() as session:
            return self._attempts.has_active_execution_for_workspace_expert(session, workspace_expert_id)

    def execution_context_for_run(self, run_id: str) -> dict:
        """返回当前 Attempt 及其唯一 Snapshot；供执行循环消费。"""
        with self.sessions.begin() as session:
            run = self._runs.get(session, run_id)
            attempt = self._attempts.active(session, run.id) or self._attempts.ensure_for_run(session, run)
            snapshot = self._attempts.snapshot(session, attempt.execution_snapshot_id)
            if snapshot is None:
                raise WorkbenchError("execution_snapshot_missing", "RunAttempt 缺少执行快照", 500)
            toolchain = None
            if snapshot.toolchain:
                try:
                    toolchain = ToolchainGrant.from_dict(snapshot.toolchain)
                except (KeyError, TypeError, ValueError) as exc:
                    raise WorkbenchError(
                        "execution_snapshot_toolchain_invalid",
                        "ExecutionSnapshot ToolchainGrant 无法复核",
                        500,
                    ) from exc
                if toolchain.manifest_hash != snapshot.toolchain_manifest_hash:
                    raise WorkbenchError(
                        "execution_snapshot_toolchain_invalid",
                        "ExecutionSnapshot ToolchainGrant hash 不一致",
                        500,
                    )
            elif snapshot.toolchain_manifest_hash:
                raise WorkbenchError(
                    "execution_snapshot_toolchain_invalid",
                    "ExecutionSnapshot 声明 toolchain hash 但缺少 ToolchainGrant",
                    500,
                )
            return {"run": run, "attempt": attempt, "snapshot": snapshot, "toolchain": toolchain}

    def current_attempt_id(self, run_id: str) -> str | None:
        attempt = self.active_attempt_for_run(run_id)
        if attempt is not None:
            return attempt.id
        attempts = self.attempts_for_run(run_id)
        return attempts[-1].id if attempts else None

    def create_invocation(
        self,
        *,
        run_id: str,
        attempt_id: str,
        invocation_thread_id: str,
        parent_invocation_id: str | None = None,
        main_thread_id: str | None = None,
        workspace_expert_id: str | None = None,
        status: str = "pending",
        usage: dict | None = None,
        error: str | None = None,
    ):
        with self.sessions.begin() as session:
            if self.engine.dialect.name == "sqlite":
                session.execute(text("BEGIN IMMEDIATE"))
            self._require_active_attempt(session, run_id, attempt_id)
            run = self._require_accepting_calls(session, run_id)
            if main_thread_id is not None:
                if run.conversation_id != main_thread_id:
                    raise ConflictError("execution_identity_stale", "子调用不属于当前主线程")
                main = self._ensure_main_invocation(session, run, attempt_id)
                if parent_invocation_id is not None and parent_invocation_id != main.id:
                    raise ConflictError("execution_identity_stale", "父调用与当前主线程不一致")
                parent_invocation_id = main.id
            elif parent_invocation_id is not None:
                parent = self._attempts.invocation(session, parent_invocation_id)
                if parent is None or parent.run_id != run_id or parent.attempt_id != attempt_id:
                    raise ConflictError("execution_identity_stale", "父调用不属于当前 Attempt")
            invocation = self._attempts.create_invocation(
                session,
                run_id=run_id,
                attempt_id=attempt_id,
                invocation_thread_id=invocation_thread_id,
                parent_invocation_id=parent_invocation_id,
                workspace_expert_id=workspace_expert_id,
                status=status,
                usage=usage,
                error=error,
            )
            RunBudget(run).reserve(
                attempt_id,
                f"invocation:{invocation.id}",
                "invocation",
                {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            )
            return invocation

    def update_invocation(
        self,
        invocation_id: str,
        *,
        expected_attempt_id: str | None = None,
        status: str | None = None,
        usage: dict | None = None,
        error: str | None = None,
        started: bool = False,
        ended: bool = False,
    ):
        with self.sessions.begin() as session:
            invocation = self._attempts.update_invocation(
                session,
                invocation_id,
                expected_attempt_id=expected_attempt_id,
                status=status,
                usage=usage,
                error=error,
                started=started,
                ended=ended,
            )
            if ended or invocation.status in TERMINAL_INVOCATION_STATUSES:
                run = self._runs.get(session, invocation.run_id)
                attempt = session.get(RunAttemptRecord, invocation.attempt_id)
                RunBudget(run).settle_if_reserved(attempt, f"invocation:{invocation.id}", usage)
            return invocation

    def invocations_for_run(self, run_id: str) -> list[AgentInvocationRecord]:
        with self.sessions() as session:
            self._runs.get(session, run_id)
            return self._attempts.invocations_for_run(session, run_id)

    def expert_id_for_workspace_expert(self, workspace_expert_id: str) -> str | None:
        """准入锁需要同时覆盖实例与 Expert 定义，避免更新/准入交错。"""
        with self.sessions() as session:
            instance = session.get(WorkspaceExpertRecord, workspace_expert_id)
            return instance.expert_id if instance is not None else None

    def workspace_expert_execution(self, workspace_expert_id: str) -> WorkspaceExpertExecution | None:
        """读取实例执行视图；不存在时返回 None，归档状态交给应用层判定。"""
        with self.sessions() as session:
            instance = session.get(WorkspaceExpertRecord, workspace_expert_id)
            if instance is None:
                return None
            expert = session.get(ExpertRecord, instance.expert_id)
            workspace = session.get(WorkspaceRecord, instance.workspace_id)
            if expert is None or workspace is None:
                return None
            return WorkspaceExpertExecution(
                workspace_expert_id=instance.id,
                workspace_id=instance.workspace_id,
                expert_id=instance.expert_id,
                runtime_home=instance.runtime_home,
                workspace_root=workspace.root_path,
                **workspace_expert_config(instance),
                a2ui_enabled=False,
                workspace_expert_archived=instance.archived_at is not None,
                expert_archived=expert.archived_at is not None,
                workspace_archived=workspace.archived_at is not None,
            )

    def require_workspace_expert_execution(
        self,
        workspace_expert_id: str,
        *,
        workspace_id: str,
    ) -> WorkspaceExpertExecution:
        """校验实例可作为下一次 Attempt 主执行者；历史解析不使用本入口。"""
        execution = self.workspace_expert_execution(workspace_expert_id)
        if execution is None:
            raise NotFoundError("workspace_expert_not_found", "WorkspaceExpert 不存在")
        if execution.workspace_id != workspace_id:
            raise ConflictError(
                "workspace_expert_workspace_mismatch",
                "WorkspaceExpert 与 Conversation 不属于同一 Workspace",
            )
        if execution.workspace_expert_archived:
            raise ConflictError("workspace_expert_archived", "已归档的 WorkspaceExpert 不能执行")
        if execution.expert_archived:
            raise ConflictError("expert_archived", "所属 Expert 已归档")
        if execution.workspace_archived:
            raise ConflictError("workspace_archived", "所属 Workspace 已归档")
        if not execution.has_complete_config:
            raise ConflictError("workspace_expert_config_invalid", "缺少固定版本配置，请先显式同步 WorkspaceExpert")
        home = Path(execution.runtime_home)
        if not home.is_absolute() or home.is_symlink() or not home.is_dir():
            raise ConflictError("workspace_expert_runtime_missing", "WorkspaceExpert 执行目录不可用")
        return execution

    @staticmethod
    def _has_later_intent(session, run, attempt) -> bool:
        later = (
            select(RunRecord.id)
            .outerjoin(RunAttemptRecord, RunAttemptRecord.run_id == RunRecord.id)
            .where(
                RunRecord.conversation_id == run.conversation_id,
                RunRecord.id != run.id,
                (RunRecord.created_at >= attempt.created_at) | (RunAttemptRecord.created_at >= attempt.created_at),
            )
        )
        return session.scalar(later.limit(1)) is not None

    def _resume_source(self, session, run):
        if run.status != "interrupted" or self._runs.active_for_conversation(session, run.conversation_id):
            raise ConflictError("resume_status_conflict", "只能恢复无活动执行的中断 Run")
        attempt = self._attempts.latest(session, run.id)
        if not attempt or attempt.status != "interrupted":
            raise ConflictError("resume_status_conflict", "缺少已中断的 Attempt")
        if self._has_later_intent(session, run, attempt):
            raise ConflictError("resume_later_intent", "会话已有后续用户意图")
        if attempt.unknown_side_effects or self._side_effects.open_unknown(
            session, run.id, attempt.id, include_started=True
        ):
            raise ConflictError("run_unknown_side_effects", "请先逐项对账")
        if run.scope_kind == "workspace_expert" and self._attempts.has_active_execution_for_workspace_expert(
            session, run.scope_id
        ):
            raise ConflictError("workspace_expert_busy", "该 WorkspaceExpert 仍有活动执行")
        approval = session.scalar(
            select(ApprovalRecord)
            .where(
                ApprovalRecord.run_id == run.id,
                ApprovalRecord.attempt_id == attempt.id,
            )
            .order_by(ApprovalRecord.created_at.desc())
            .limit(1)
        )
        if not approval or not isinstance(approval.checkpoint, dict):
            raise ConflictError("resume_checkpoint_missing", "没有已绑定的可信断点")
        try:
            position = Checkpoint(**approval.checkpoint["position"])
        except (TypeError, ValueError, KeyError) as exc:
            raise ConflictError("resume_checkpoint_missing", "缺少精确断点身份") from exc
        last = session.scalar(
            select(RunEventRecord).where(RunEventRecord.run_id == run.id).order_by(RunEventRecord.seq.desc()).limit(1)
        )
        # 用户中断仅允许审批水位后紧邻同一 Attempt 的一条已知中断回执。
        # 任意其他事件、序号缺口和未知结果仍按断点漂移拒绝。
        if (
            last
            and last.seq == run.seq
            and last.type == "run.interrupted"
            and last.attempt_id == attempt.id
            and last.payload == {"status": "interrupted", "reason": "interrupt_requested", "attempt_id": attempt.id}
        ):
            last = session.scalar(
                select(RunEventRecord).where(RunEventRecord.run_id == run.id, RunEventRecord.seq == run.seq - 1)
            )
        elif last and last.seq != run.seq:
            raise ConflictError("resume_watermark_changed", "断点与已提交事件水位不符")
        if (
            not last
            or last.seq != approval.checkpoint.get("seq")
            or last.type != "approval.required"
            or last.attempt_id != attempt.id
            or last.payload.get("approval_id") != approval.interrupt_id
            or last.payload.get("action_hash") != approval.action_hash
        ):
            raise ConflictError("resume_watermark_changed", "断点与已提交事件水位不符")
        if (
            approval.status != "cancelled"
            or approval.response is not None
            or position.thread_id != run.conversation_id
            or approval.conversation_id != run.conversation_id
            or approval.config_hash != run.config_hash
            or approval.runtime_revision != run.runtime_revision
            or approval.action_hash
            != self._approvals.action_hash(
                run.id, approval.interrupt_id, approval.action_payload, run.config_hash, run.runtime_revision
            )
        ):
            raise ConflictError("resume_checkpoint_changed", "审批或线程与断点不匹配")
        main = self._side_effects.main_invocation(session, run.id, attempt.id, position.thread_id)
        if not main or main.status != "interrupted" or self._has_interrupted_child(session, run, attempt.id):
            raise ConflictError("resume_invocation_conflict", "无法确认中断调用身份")
        # 仅放行前的原动作可重新申请。结果摘要与迟到补证均不能充当可回填的图结果。
        calls = {item["tool_call_id"]: item["tool"] for item in approval.action_payload.get("file_calls", [])}
        for effect in self._side_effects.for_run(session, run.id):
            if effect["attempt_id"] != attempt.id:
                continue
            if (
                effect["status"] != "accepted"
                or effect["invocation_id"] != main.id
                or effect["action_hash"] != approval.action_hash
                or calls.pop(effect["tool_call_id"], None) != effect["tool"]
            ):
                raise ConflictError("resume_result_unverified", "无法安全复用调用结果")
        if calls:
            raise ConflictError("resume_result_unverified", "缺少逐调用受理证据")
        return attempt, approval, position

    def resume_checkpoint(self, run_id: str) -> tuple[str, Checkpoint]:
        with self.sessions() as session:
            attempt, _, position = self._resume_source(session, self._runs.get(session, run_id))
            return attempt.id, position

    def resume_run(self, run_id, source, overrides, identity, request, toolchain) -> CommittedApproval:
        """在同一写锁下重读 Host 事实，创建新 Attempt 并签发全新的待决审批。"""
        with self.sessions.begin() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            run = self._runs.get(session, run_id)
            previous, approval, position = self._resume_source(session, run)
            if source != (previous.id, position):
                raise ConflictError("resume_checkpoint_changed", "恢复来源已变化")
            current = self._conversations.get(session, run.conversation_id)
            try:
                composition, latest_identity = self._resolve_composition(session, current)
                RunComposition.from_dict(run.composition_json)
            except (WorkbenchError, TypeError, ValueError) as exc:
                raise ConflictError("resume_config_changed", "当前执行组合无法核验") from exc
            expected, frozen = self._freeze(current, composition, latest_identity, request, toolchain)
            snapshot = self._attempts.snapshot(session, previous.execution_snapshot_id)
            original = run.composition_json
            if (
                latest_identity != identity
                or overrides != ModelSelection.from_config(current)
                or not snapshot
                or not original
                or current.archived_at
                or not run.config_hash
                or any(getattr(run, field) != expected[field] for field in _RUN_SNAPSHOT_FIELDS)
                or any(
                    getattr(snapshot, key) != value
                    for key, value in frozen.items()
                    if key not in {"composition_json", "toolchain"}
                )
                or snapshot.composition_json != original
                or any(
                    original.get(k) != v for k, v in composition.to_dict().items() if k not in {"created_at", "hash"}
                )
            ):
                raise ConflictError("resume_config_changed", "当前执行配置与冻结快照不符")
            self._approvals.cancel_pending(session, run_id)
            self._shell_approvals.cancel(session, run_id)
            try:
                attempt = self._attempts.create_retry(session, run, refreshed=toolchain)
            except (KeyError, AttributeError, TypeError, ValueError, ToolchainUnavailable) as exc:
                raise ConflictError("resume_config_changed", "工具链授权无法复核") from exc
            run.error = None
            self._ensure_main_invocation(session, run, attempt.id)
            renewed = self._approvals.reissue(session, run, attempt.id, approval)
            self._bind_approval(session, run, attempt, renewed)
            payload = self._approvals.public_payload(renewed)
            seq, conversation_id, operation_id = self._events.append(
                session, run_id, "approval.required", payload, attempt_id=attempt.id
            )
            return CommittedApproval(run_id, attempt.id, seq, conversation_id, operation_id, json.dumps(payload))

    def retry_run(self, run_id: str, *, expected_attempt_id: str | None = None) -> tuple[RunRecord, str]:
        run, message, _ = self._retry_run(run_id, expected_attempt_id, None)
        return run, message

    def retry_control(self, command: RunControlCommand) -> tuple[RunRecord, str | None, dict]:
        return self._retry_run(command.target_run_id, command.target_attempt_id, command)

    def _retry_run(self, run_id: str, expected_attempt_id: str | None, command: RunControlCommand | None):
        """显式重试：旧 Attempt 必须已结算且无未知副作用；新 Attempt 使用新 Snapshot。"""
        with self.sessions.begin() as session:
            if self.engine.dialect.name == "sqlite":
                session.execute(text("BEGIN IMMEDIATE"))
            run = self._runs.get(session, run_id)
            receipt = None
            if command is not None:
                receipt, replay = self._claim_control(session, run, command)
                if replay:
                    return run, None, self._input_receipt(receipt, replay=True)
            if run.status not in RUN_REOPEN_SOURCES or self._runs.active_for_conversation(session, run.conversation_id):
                raise ConflictError("run_retry_active", "Run 尚未结算，不能重试")
            previous = self._attempts.latest(session, run.id)
            if previous is None:
                previous = self._attempts.ensure_for_run(session, run)
            if expected_attempt_id is not None and previous.id != expected_attempt_id:
                raise ConflictError("control_target_conflict", "重试目标已不是最新 Attempt")
            if previous.unknown_side_effects or self._side_effects.open_unknown(
                session, run.id, previous.id, include_started=True
            ):
                raise ConflictError(
                    "run_unknown_side_effects",
                    "上一次执行存在未知副作用，不能自动重放；请先人工结算",
                )
            if run.scope_kind == "workspace_expert" and self._attempts.has_active_execution_for_workspace_expert(
                session, run.scope_id
            ):
                raise ConflictError("workspace_expert_busy", "该 WorkspaceExpert 仍有活动执行")
            original = self._conversations.user_message_for_run(session, run.id)
            if original is None:
                raise WorkbenchError("run_message_missing", "Run 缺少原始用户消息，不能重试", 500)
            self._approvals.cancel_pending(session, run_id)
            self._shell_approvals.cancel(session, run_id)
            replacement = self._attempts.create_retry(session, run)
            if receipt is not None:
                receipt.status = "accepted"
                receipt.ready_after_attempt_id = replacement.id
                receipt.consumed_at = iso_now()
            run.status = aggregate_run_status(attempt.status for attempt in self._attempts.for_run(session, run.id))
            run.error = None
            run.updated_at = iso_now()
            session.flush()
            return run, original.content, self._input_receipt(receipt) if receipt is not None else None

    @staticmethod
    def _check_run_operation(session, conversation_id: str, operation_id: str) -> None:
        # 升级演练会在 0036 及更早的库上构造历史 Run。
        if not inspect(session.connection()).has_table(QueuedInputRecord.__tablename__):
            return
        existing = session.scalar(
            select(QueuedInputRecord.id).where(
                QueuedInputRecord.conversation_id == conversation_id,
                QueuedInputRecord.operation_id == operation_id,
            )
        )
        if existing is not None:
            raise ConflictError("operation_id_conflict", "该 operation_id 已用于会话控制输入")

    def find_run_by_operation(self, conversation_id: str, operation_id: str) -> RunRecord | None:
        with self.sessions() as session:
            self._check_run_operation(session, conversation_id, operation_id)
            return self._runs.find_by_operation(session, conversation_id, operation_id)

    def active_run_for_conversation(self, conversation_id: str) -> RunRecord | None:
        with self.sessions() as session:
            return self._runs.active_for_conversation(session, conversation_id)

    def create_conversation(
        self,
        workspace_id: str | None,
        title: str,
        *,
        expert_owner_id: str | None = None,
    ) -> ConversationRecord:
        if expert_owner_id is not None:
            with self.sessions.begin() as session:
                expert = session.get(ExpertRecord, expert_owner_id)
                if expert is None:
                    raise WorkbenchError("expert_not_found", "Expert 不存在", 404)
                if expert.archived_at is not None:
                    raise ConflictError("expert_archived", "已归档的 Expert 不能创建直属会话，请先恢复")
                return self._conversations.create(
                    session,
                    workspace_id=None,
                    expert_owner_id=expert_owner_id,
                    title=title,
                )
        resolved_id = workspace_id or self.current_workspace_id()
        workspace = self.get_workspace(resolved_id)
        if workspace.archived_at is not None:
            raise ConflictError("workspace_archived", "已归档的工作区不能创建会话，请先恢复")
        with self.sessions.begin() as session:
            self._workspaces.get_runtime_config(session, resolved_id)
            return self._conversations.create(
                session,
                workspace_id=resolved_id,
                expert_owner_id=None,
                title=title,
            )

    @staticmethod
    def _policy_payload(policy) -> dict:
        return {
            "mode": policy.mode,
            "readable_roots": [root.as_posix() for root in policy.readable_roots],
            "writable_roots": [root.as_posix() for root in policy.writable_roots],
            "network": policy.network,
            "env_allowlist": sorted(policy.env_allowlist),
            "additional_toolchain_roots": [root.as_posix() for root in policy.additional_toolchain_roots],
            "limits": {
                "wall_seconds": policy.limits.wall_seconds,
                "cpu_seconds": policy.limits.cpu_seconds,
                "memory_bytes": policy.limits.memory_bytes,
                "process_count": policy.limits.process_count,
                "output_bytes": policy.limits.output_bytes,
            },
        }

    def _freeze(self, conversation, composition, identity, runtime_request, toolchain):
        snapshot = (
            dict(runtime_request.run_snapshot())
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
        snapshot["scope_kind"] = identity.scope_kind
        snapshot["scope_id"] = identity.scope_id
        system_prompt = (runtime_request.system_prompt if runtime_request is not None else identity.prompt) or ""
        snapshot["system_prompt"] = system_prompt
        snapshot["prompt_hash"] = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()
        composition_payload = composition.to_dict()
        # Host 在冻结 Snapshot 前把 grant roots 纳入同一策略，确保持久化的
        # policy_hash 可被原样恢复并交给 bwrap；模型与请求不能扩大该集合。
        policy = workspace_sandbox_policy(
            identity.workspace,
            additional_toolchain_roots=(
                tuple(root.host_realpath for root in toolchain.roots) if toolchain is not None else ()
            ),
        )
        attempt_snapshot = {
            **snapshot,
            "policy_hash": policy_hash(policy),
            "policy": self._policy_payload(policy),
            "resolved_capabilities": {"a2ui_enabled": bool(snapshot.get("a2ui_enabled"))},
            "working_root": identity.workspace,
            "runtime_home": identity.agent_home,
            "memory_namespace": identity.memory_namespace,
            "composition_json": composition_payload,
            "toolchain": toolchain.to_dict() if toolchain is not None else None,
            "toolchain_manifest_hash": toolchain.manifest_hash if toolchain is not None else "",
        }
        run_snapshot = {field: snapshot.get(field) for field in _RUN_SNAPSHOT_FIELDS}
        run_snapshot["composition_json"] = composition_payload
        return run_snapshot, attempt_snapshot

    def _replay_run(self, session, conversation_id, operation_id, message) -> RunRecord | None:
        existing = self._runs.find_by_operation(session, conversation_id, operation_id)
        if existing is not None:
            original = self._conversations.user_message_for_run(session, existing.id)
            if original and original.content != message:
                raise ConflictError("operation_id_conflict", "同一 operation_id 不能用于不同消息")
            self._attempts.ensure_for_run(session, existing)
        return existing

    def create_run(
        self,
        conversation_id: str,
        operation_id: str,
        message: str,
        runtime_request=None,
        *,
        composition: RunComposition | None = None,
        identity: RuntimeIdentity | None = None,
        toolchain: ToolchainGrant | None = None,
        budget: dict | None = None,
    ) -> tuple[RunRecord, bool]:
        conversation = self.get_conversation(conversation_id)
        # 幂等重放必须先于组合解析：同一个 operation_id 只返回原 Run，不能因为
        # 执行者随后被归档或草稿变化而重新校验当前组合。
        with self.sessions.begin() as session:
            self._check_run_operation(session, conversation_id, operation_id)
            existing = self._replay_run(session, conversation_id, operation_id, message)
            if existing is not None:
                return existing, True
        if composition is None or identity is None:
            composition, identity = self.resolve_run_composition(conversation)
        if conversation.expert_owner_id is not None:
            if identity.scope_kind != "expert" or identity.scope_id != conversation.expert_owner_id:
                raise WorkbenchError("conversation_owner_invalid", "Conversation 所有权与运行身份作用域不一致", 500)
        elif identity.workspace_id != conversation.workspace_id:
            raise WorkbenchError("conversation_owner_invalid", "Conversation 所有权与运行身份作用域不一致", 500)
        if identity.scope_kind == "workspace_expert":
            self.require_workspace_expert_execution(
                identity.scope_id,
                workspace_id=conversation.workspace_id or identity.workspace_id,
            )
        run_snapshot, attempt_snapshot = self._freeze(conversation, composition, identity, runtime_request, toolchain)
        if budget is not None:
            frozen = budget_snapshot(budget)
            run_snapshot["usage_ledger"] = {"_budget": {"limits": frozen["limits"]}}
            attempt_snapshot["resolved_capabilities"]["run_budget"] = frozen
        try:
            with self.sessions.begin() as session:
                # 与控制输入使用相同的 SQLite 写锁，避免两张表同时通过判重。
                if self.engine.dialect.name == "sqlite":
                    session.execute(text("BEGIN IMMEDIATE"))
                existing = self._replay_run(session, conversation_id, operation_id, message)
                if existing is not None:
                    return existing, True
                if self._runs.active_for_conversation(session, conversation_id):
                    raise WorkbenchError("run_already_active", "当前会话已有活动 Run")
                run, _ = self._insert_run(
                    session,
                    conversation_id,
                    operation_id,
                    message,
                    identity,
                    composition,
                    run_snapshot,
                    attempt_snapshot,
                )
                return run, False
        except IntegrityError as exc:
            with self.sessions() as session:
                existing = self._replay_run(session, conversation_id, operation_id, message)
                if existing:
                    return existing, True
            raise WorkbenchError("run_already_active", "当前会话已有活动 Run") from exc

    def _insert_run(
        self, session, conversation_id, operation_id, message, identity, composition, run_snapshot, attempt_snapshot
    ) -> tuple[RunRecord, RunAttemptRecord]:
        """普通准入和 Queue 领取共用实例占用检查、初始事件和消息写入。"""
        if identity.scope_kind == "workspace_expert" and self._attempts.has_active_execution_for_workspace_expert(
            session, identity.scope_id
        ):
            raise ConflictError("workspace_expert_busy", "该 WorkspaceExpert 仍有活动执行")
        self._check_run_operation(session, conversation_id, operation_id)
        run = self._runs.create(session, conversation_id, operation_id, run_snapshot)
        attempt = self._attempts.create_initial(session, run, attempt_snapshot)
        self._events.append(
            session,
            run.id,
            "run.composition_selected",
            {
                "run_id": run.id,
                "attempt_id": attempt.id,
                "composition_hash": composition.hash,
                "composition": run_snapshot["composition_json"],
            },
            attempt_id=attempt.id,
        )
        session.refresh(run)
        self._conversations.add_message(session, conversation_id, run.id, "user", message)
        self._conversations.touch_for_new_run(session, conversation_id, message)
        return run, attempt

    @staticmethod
    def _input_receipt(record: QueuedInputRecord, *, replay: bool = False) -> dict:
        return {
            "id": record.id,
            "conversation_id": record.conversation_id,
            "operation_id": record.operation_id,
            "kind": record.kind,
            "message": record.message,
            "sequence": record.sequence,
            "target_run_id": record.target_run_id,
            "target_attempt_id": record.target_attempt_id,
            "ready_after_attempt_id": record.ready_after_attempt_id,
            "result_attempt_id": record.ready_after_attempt_id if record.kind == "retry" else None,
            "expected_run_seq": record.expected_run_seq,
            "source": record.source,
            "status": record.status,
            "error_code": record.error_code,
            "consumed_run_id": record.consumed_run_id,
            "claimed_at": record.claimed_at,
            "consumed_at": record.consumed_at,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "idempotent_replay": replay,
        }

    @staticmethod
    def _queue_available(run: RunRecord | None, attempt: RunAttemptRecord | None) -> bool:
        return (
            run is not None
            and run.status in QUEUE_ADMISSION_STATUSES
            and attempt is not None
            and attempt.status in QUEUE_ADMISSION_STATUSES
        )

    def input_capabilities(self, conversation_id: str) -> dict:
        with self.sessions() as session:
            self._conversations.get(session, conversation_id)
            run = self._runs.active_for_conversation(session, conversation_id)
            attempt = self._attempts.active(session, run.id) if run else None
            return {
                "target_run_id": run.id if run else None,
                "target_attempt_id": attempt.id if attempt else None,
                "expected_run_seq": run.seq if run else None,
                "queue_available": self._queue_available(run, attempt),
                "steer_available": False,
                "steer_error_code": STEER_UNAVAILABLE,
            }

    @staticmethod
    def _next_input_sequence(session, conversation_id: str) -> int:
        return (
            session.scalar(
                select(QueuedInputRecord.sequence)
                .where(QueuedInputRecord.conversation_id == conversation_id)
                .order_by(QueuedInputRecord.sequence.desc())
                .limit(1)
            )
            or 0
        ) + 1

    def _claim_control(self, session, run, command: RunControlCommand) -> tuple[QueuedInputRecord, bool]:
        conversation_id = run.conversation_id
        if self._runs.find_by_operation(session, conversation_id, command.operation_id) is not None:
            raise ConflictError("operation_id_conflict", "该 operation_id 已用于 Run")
        record = session.scalar(
            select(QueuedInputRecord).where(
                QueuedInputRecord.conversation_id == conversation_id,
                QueuedInputRecord.operation_id == command.operation_id,
            )
        )
        if record is not None:
            if (
                record.kind != command.kind
                or record.target_run_id != run.id
                or record.target_attempt_id != command.target_attempt_id
                or record.source != command.source
                or (command.expected_run_seq is not None and record.expected_run_seq != command.expected_run_seq)
            ):
                raise ConflictError("operation_id_conflict", "同一 operation_id 不能用于不同控制输入")
            return record, True
        latest = self._attempts.latest(session, run.id)
        if (
            latest is None
            or latest.id != command.target_attempt_id
            or (command.expected_run_seq is not None and run.seq != command.expected_run_seq)
        ):
            raise ConflictError("control_target_conflict", "控制目标或期望版本已变化")
        record = QueuedInputRecord(
            conversation_id=conversation_id,
            operation_id=command.operation_id,
            kind=command.kind,
            message="",
            sequence=self._next_input_sequence(session, conversation_id),
            target_run_id=run.id,
            target_attempt_id=latest.id,
            ready_after_attempt_id=latest.id,
            expected_run_seq=run.seq,
            source=command.source,
            status="cancelling",
            claimed_at=iso_now(),
        )
        session.add(record)
        return record, False

    @staticmethod
    def _finish_stop(record, status: str, unknown: bool) -> None:
        record.status = status
        record.error_code = "run_unknown_side_effects" if unknown else None
        record.consumed_at = iso_now()

    def _finish_stops(self, session, attempt, status: str) -> None:
        if not inspect(session.connection()).has_table(QueuedInputRecord.__tablename__):
            return
        for record in session.scalars(
            select(QueuedInputRecord).where(
                QueuedInputRecord.target_attempt_id == attempt.id,
                QueuedInputRecord.status == "cancelling",
            )
        ):
            self._finish_stop(record, status, attempt.unknown_side_effects)

    def begin_stop(self, command: RunControlCommand) -> dict:
        """操作占位、停止准入和审批回收共享事务，最终回执随终态提交。"""
        with self.sessions.begin() as session:
            if self.engine.dialect.name == "sqlite":
                session.execute(text("BEGIN IMMEDIATE"))
            run = self._runs.get(session, command.target_run_id)
            record, replay = self._claim_control(session, run, command)
            if not replay:
                if run.status in TERMINAL_STATUSES:
                    attempt = self._attempts.latest(session, run.id)
                    self._finish_stop(record, run.status, attempt.unknown_side_effects)
                elif run.status != "cancelling":
                    self._runs.transition(
                        session, run.id, ACTIVE_STATUSES, "cancelling", expected_attempt_id=command.target_attempt_id
                    )
                    self._approvals.cancel_pending(session, run.id)
                    self._shell_approvals.cancel(session, run.id)
                session.flush()
            return self._input_receipt(record, replay=replay)

    def submit_input(self, conversation_id: str, command: ConversationInputCommand) -> dict:
        """持久化独立控制 operation；Steer 无安全点时只返回不可用回执。"""
        with self.sessions.begin() as session:
            if self.engine.dialect.name == "sqlite":
                session.execute(text("BEGIN IMMEDIATE"))
            self._conversations.get(session, conversation_id)
            if self._runs.find_by_operation(session, conversation_id, command.operation_id) is not None:
                raise ConflictError("operation_id_conflict", "该 operation_id 已用于 Run")
            existing = session.scalar(
                select(QueuedInputRecord).where(
                    QueuedInputRecord.conversation_id == conversation_id,
                    QueuedInputRecord.operation_id == command.operation_id,
                )
            )
            if existing is not None:
                if (
                    existing.kind != command.kind
                    or existing.message != command.message
                    or existing.target_run_id != command.target_run_id
                    or existing.target_attempt_id != command.target_attempt_id
                    or existing.expected_run_seq != command.expected_run_seq
                    or existing.source != command.source
                ):
                    raise ConflictError("operation_id_conflict", "同一 operation_id 不能用于不同控制输入")
                return self._input_receipt(existing, replay=True)
            run = self._runs.get(session, command.target_run_id)
            if run.conversation_id != conversation_id:
                raise ConflictError("control_target_mismatch", "控制输入目标不属于当前会话")
            attempt = self._attempts.active(session, run.id)
            if (
                not self._queue_available(run, attempt)
                or attempt.id != command.target_attempt_id
                or run.seq != command.expected_run_seq
            ):
                raise ConflictError("control_target_conflict", "目标 Run/Attempt 或期望版本已变化")
            if command.kind == "steer" and (run.status != "running" or attempt.status != "running"):
                raise ConflictError("control_target_conflict", "Steer 目标不是当前 running 主 Attempt")
            sequence = self._next_input_sequence(session, conversation_id)
            kind = command.kind
            record = QueuedInputRecord(
                conversation_id=conversation_id,
                operation_id=command.operation_id,
                kind=kind,
                message=command.message,
                sequence=sequence,
                target_run_id=run.id,
                target_attempt_id=attempt.id,
                ready_after_attempt_id=attempt.id,
                expected_run_seq=command.expected_run_seq,
                source=command.source,
                status="unavailable" if kind == "steer" else "queued",
                error_code=STEER_UNAVAILABLE if kind == "steer" else None,
            )
            session.add(record)
            session.flush()
            return self._input_receipt(record)

    def input_receipt(self, conversation_id: str, input_id: str) -> dict:
        with self.sessions() as session:
            record = session.get(QueuedInputRecord, input_id)
            if record is None or record.conversation_id != conversation_id:
                raise NotFoundError("input_not_found", "会话输入不存在")
            return self._input_receipt(record)

    def inputs_for_conversation(self, conversation_id: str) -> list[dict]:
        with self.sessions() as session:
            self._conversations.get(session, conversation_id)
            records = session.scalars(
                select(QueuedInputRecord)
                .where(QueuedInputRecord.conversation_id == conversation_id)
                .order_by(QueuedInputRecord.sequence)
            ).all()
            return [self._input_receipt(record) for record in records]

    @staticmethod
    def _queued_inputs(conversation_id: str):
        return (
            select(QueuedInputRecord)
            .where(QueuedInputRecord.conversation_id == conversation_id, QueuedInputRecord.status == "queued")
            .order_by(QueuedInputRecord.sequence)
        )

    def queue_head_ready(self, conversation_id: str, attempt_id: str) -> bool:
        """空队列跳过运行时准备。领取事务必须重新检查队首。"""
        with self.sessions() as session:
            head = session.scalar(self._queued_inputs(conversation_id).limit(1))
            return head is not None and head.ready_after_attempt_id == attempt_id

    def promote_queued_input(
        self,
        conversation_id: str,
        trigger: CompletedAttempt | ConfirmInput,
        *,
        runtime_request,
        composition: RunComposition,
        identity: RuntimeIdentity,
        toolchain: ToolchainGrant | None,
    ) -> tuple[AdmittedRun, str] | None:
        """队首领取、新 Run/Attempt、用户消息与消费回执只有一个提交点。"""
        with self.sessions.begin() as session:
            if self.engine.dialect.name == "sqlite":
                session.execute(text("BEGIN IMMEDIATE"))
            pending = session.scalars(self._queued_inputs(conversation_id).limit(2)).all()
            if not pending or self._runs.active_for_conversation(session, conversation_id) is not None:
                return None
            head = pending[0]
            if isinstance(trigger, ConfirmInput):
                if head.id != trigger.input_id:
                    return None
                # 转交后必须对账的是上一条消费产生的 Attempt，原始目标只用于重放。
                previous = session.get(RunAttemptRecord, head.ready_after_attempt_id)
                if previous is None or previous.status not in TERMINAL_STATUSES:
                    return None
                if previous.unknown_side_effects or self._side_effects.open_unknown(
                    session, previous.run_id, previous.id, include_started=True
                ):
                    raise ConflictError("run_unknown_side_effects", "请先对账队首前置 Attempt 的未知副作用")
            else:
                completed = self._runs.get(session, trigger.run_id)
                latest = self._attempts.latest(session, trigger.run_id)
                if (
                    completed.conversation_id != conversation_id
                    or completed.status != "succeeded"
                    or latest is None
                    or latest.id != trigger.attempt_id
                    or head.ready_after_attempt_id != latest.id
                    or latest.status != "succeeded"
                    or latest.unknown_side_effects
                    or self._side_effects.open_unknown(session, completed.id, latest.id, include_started=True)
                    or self._has_later_intent(session, completed, latest)
                ):
                    return None
            conversation = self._conversations.get(session, conversation_id)
            if conversation.archived_at is not None:
                return None
            run_snapshot, attempt_snapshot = self._freeze(
                conversation, composition, identity, runtime_request, toolchain
            )
            run, attempt = self._insert_run(
                session,
                conversation.id,
                "op_" + new_id(),
                head.message,
                identity,
                composition,
                run_snapshot,
                attempt_snapshot,
            )
            # 人工确认只授权所选输入，不连带放行其他待确认项。
            if isinstance(trigger, CompletedAttempt) and len(pending) == 2:
                pending[1].ready_after_attempt_id = attempt.id
            now = iso_now()
            head.status = "consumed"
            head.consumed_run_id = run.id
            head.claimed_at = now
            head.consumed_at = now
            head.updated_at = now
            return AdmittedRun.from_record(run), head.message

    def runtime_ids_for_provider(self, provider_id: str) -> set[str]:
        with self.sessions() as session:
            runtime_ids = self._experts.ids_for_provider(session, provider_id)
            runtime_ids.update(self._workspaces.runtime_config_ids_for_provider(session, provider_id))
            runtime_ids.update(self._conversations.runtime_ids_for_provider(session, provider_id))
            runtime_ids.update(self._runs.runtime_ids_for_provider(session, provider_id))
            return runtime_ids

    def provider_bound_runtime_ids(self, provider_id: str) -> set[str]:
        """仍在 Expert 或 WRC 中绑定该 Provider 的运行配置；会话级覆盖可随删除解绑。"""
        with self.sessions() as session:
            runtime_ids = self._experts.ids_for_provider(session, provider_id)
            runtime_ids.update(self._workspaces.runtime_config_ids_for_provider(session, provider_id))
            return runtime_ids

    def provider_active_run_ids(self, provider_id: str) -> set[str]:
        """删除前只阻止仍引用该 Provider 的活动 Run。"""
        with self.sessions() as session:
            return self._runs.active_run_ids_for_provider(session, provider_id)

    def detach_provider(self, provider_id: str, session) -> set[str]:
        """解除当前绑定并返回需要失效的运行身份；历史 Run 快照保持不变。"""
        runtime_ids = self._experts.detach_provider(session, provider_id)
        runtime_ids.update(self._workspaces.detach_provider(session, provider_id))
        runtime_ids.update(self._conversations.detach_provider(session, provider_id))
        return runtime_ids

    def has_active_for_expert(self, expert_id: str) -> bool:
        """Expert 直属或 WorkspaceExpert Snapshot 中仍有活动 Attempt。"""
        with self.sessions() as session:
            return self._runs.has_active_for_expert(session, expert_id)

    def active_runtime_ids(self, runtime_ids: set[str] | None = None) -> set[str]:
        with self.sessions() as session:
            return self._runs.active_runtime_ids(session, runtime_ids)

    def bump_runtime_revisions(self, runtime_ids: set[str]) -> None:
        if not runtime_ids:
            return
        with self.sessions.begin() as session:
            self._experts.bump_runtime_revisions(session, runtime_ids)
            self._workspaces.bump_runtime_revisions(session, runtime_ids)

    def transition(
        self,
        run_id: str,
        expected: str | tuple[str, ...] | list[str] | set[str],
        target: str,
        error: str | None = None,
        *,
        unknown_side_effects: bool | None = None,
        expected_attempt_id: str | None = None,
        terminal_payload: dict | None = None,
    ) -> RunRecord | CommittedTerminal:
        """条件推进 Run 与当前 Attempt。执行循环的终态、回执和事件共用本事务。"""
        if terminal_payload is not None and (target not in TERMINAL_STATUSES or not expected_attempt_id):
            raise ValueError("终态事件必须绑定当前 Attempt")
        if target not in RUN_STATUSES:
            raise ValueError(f"未知 Run 状态: {target}")
        with self.sessions.begin() as session:
            if expected_attempt_id is not None:
                self._require_active_attempt(session, run_id, expected_attempt_id)
            run = self._runs.transition(
                session,
                run_id,
                expected,
                target,
                error,
                expected_attempt_id=expected_attempt_id,
            )
            # 回收授权与状态迁移同一事务提交，旧 executor 收尾不能撤销新 Attempt 的审批。
            if target == "cancelling" or target in TERMINAL_STATUSES:
                if target == "succeeded":
                    self._approvals.resolve(session, run.id, True)
                else:
                    self._approvals.cancel_pending(session, run.id)
                self._shell_approvals.cancel(session, run.id)
            if target in TERMINAL_STATUSES:
                active = self._attempts.active(session, run.id)
                if active is not None:
                    # 仅经过 cancelling 并等到运行时退出的停止流程可释放子占用。
                    # 普通状态投影漂移时仍由持久 Invocation 阻止实例变更。
                    children = self._open_children(session, run, active.id) if expected == "cancelling" else ()
                    for child in children:
                        self._attempts.update_invocation(
                            session,
                            child.id,
                            expected_attempt_id=active.id,
                            status="interrupted",
                            error="父执行结束时子调用缺少结果",
                            ended=True,
                        )
                        unknown_side_effects = True
                    self._side_effects.mark_open_unknown(
                        session,
                        run.id,
                        active.id,
                        reason="attempt_ended_without_result",
                        evidence_ref=target,
                    )
                    # 流异常和取消可能绕过正常收尾，按本次 Attempt 的持久工具事实兜底。
                    calls, flagged = self._events.unknown_side_effect_facts(
                        session,
                        run.id,
                        active.id,
                        exclude_calls=self._side_effects.call_ids(session, run.id, active.id),
                    )
                    if calls or flagged or self._side_effects.open_unknown(session, run.id, active.id):
                        unknown_side_effects = True
                    if expected == "cancelling" and (
                        unknown_side_effects or self._has_interrupted_child(session, run, active.id)
                    ):
                        # 最后一条结果可能在 ChangeSet 收尾期间提交。以写事务内的事实为准。
                        unknown_side_effects = True
                        target = run.status = "interrupted"
                        error = run.error = "工具或子调用的结果未知，请先对账"
                    self._finish_main_invocation(session, run, active, target, error)
            attempt = self._attempts.sync_run_status(
                session,
                run,
                target,
                error,
                unknown_side_effects=unknown_side_effects,
            )
            if target in TERMINAL_STATUSES and attempt is not None and expected == "cancelling":
                self._finish_stops(session, attempt, target)
            if target == "running":
                self._ensure_main_invocation(session, run, attempt.id)
            # cancelling 是 Run 的资源结算宽限期，没有对应 Attempt 状态；
            # 其余 Run 事实必须能从 Attempt 完整汇总。
            if target != "cancelling":
                aggregated = aggregate_run_status(attempt.status for attempt in self._attempts.for_run(session, run.id))
                if aggregated != run.status:
                    run.status = aggregated
                    run.updated_at = iso_now()
            if target in TERMINAL_STATUSES and attempt is not None:
                RunBudget(run).finish_attempt(attempt)
            if terminal_payload is not None:
                return self._append_terminal(session, run, attempt, terminal_payload)
            return run

    def _append_terminal(self, session, run, attempt, payload: dict) -> CommittedTerminal:
        # 事务内复核可能把 cancelled 改为 interrupted，广播必须使用最终事实。
        payload = {**payload, "status": run.status}
        if attempt.unknown_side_effects:
            payload["unknown_side_effects"] = True
        event_type = "run.completed" if run.status == "succeeded" else "run." + run.status
        seq, conversation_id, operation_id = self._events.append(
            session, run.id, event_type, payload, attempt_id=attempt.id
        )
        return CommittedTerminal(
            run.id, attempt.id, seq, conversation_id, operation_id, run.status, event_type, json.dumps(payload)
        )

    def set_run_status(self, run_id: str, status: str, error: str | None = None) -> RunRecord:
        """兼容入口；所有状态写入仍经过条件迁移，不能再无条件覆盖。"""
        return self.transition(run_id, RUN_STATUSES, status, error)

    def append_event(
        self,
        run_id: str,
        event_type: str,
        payload: dict,
        durable: bool = True,
        attempt_id: str | None = None,
        *,
        allow_historical_attempt: bool = False,
        extra_append=None,
    ) -> tuple[int, str, str] | None:
        """序号分配、Run.seq 与持久事件在同一事务内提交，失败不留下序号洞。

        extra_append 回调与事件共享事务，异常整体回滚，返回拒绝原因时只提交拒绝状态。
        FileRelease 只随持久 tool.started 逐项提交，不在领取审批时放行。
        SideEffectResult 的首次结果与事件一同提交，历史补证或重复结果只核对原记录，
        返回 None，不分配序号也不触发广播。
        """
        with self.sessions.begin() as session:
            if extra_append is not None and self.engine.dialect.name == "sqlite":
                # 账本复核前取得写锁，避免等待其他写入时审批过期或 Attempt 被切换。
                session.execute(text("BEGIN IMMEDIATE"))
            if event_type in ("tool.started", "invocation.tool.started") and not allow_historical_attempt:
                self._require_accepting_calls(session, run_id)
            if isinstance(extra_append, FileRelease):
                if event_type != "tool.started" or not durable or not attempt_id or allow_historical_attempt:
                    raise ConflictError("approval_target_mismatch", "文件放行必须提交当前 Attempt 的启动事件")
                self._release_file_side_effect(session, run_id, attempt_id, payload, extra_append)
                extra_append = None
            if isinstance(extra_append, SideEffectResult):
                if not self._append_side_effect_result(session, run_id, attempt_id, event_type, payload, extra_append):
                    return None
                extra_append = None
            guarded = (
                attempt_id is not None
                or event_type.startswith("execution.")
                or (event_type.startswith("tool.") and "execution_id" in payload)
            )
            if guarded:
                if allow_historical_attempt:
                    attempt = session.get(RunAttemptRecord, attempt_id) if attempt_id is not None else None
                    if attempt is None or attempt.run_id != run_id:
                        raise ValueError("事件不属于当前 Attempt")
                    if (
                        event_type in {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}
                        and self._attempts.latest(session, run_id).id != attempt_id
                    ):
                        return None
                    if event_type.startswith("execution."):
                        check_execution_event(event_type, payload, attempt.id, durable=durable)
                else:
                    active = self._attempts.active(session, run_id)
                    if active is None or attempt_id != active.id:
                        raise ValueError("事件不属于当前 Attempt")
                    if event_type.startswith("execution."):
                        check_execution_event(event_type, payload, active.id, durable=durable)
            resolved = attempt_id or self._attempts.active(session, run_id)
            resolved_id = resolved.id if hasattr(resolved, "id") else resolved
            if resolved_id is None:
                latest = self._attempts.latest(session, run_id)
                resolved_id = latest.id if latest is not None else None
            # 过期拒绝只提交审批状态，不分配事件序号。其他异常仍回滚整个写单元。
            rejection = extra_append(session) if extra_append is not None else None
            if rejection is None:
                return self._events.append(session, run_id, event_type, payload, durable, attempt_id=resolved_id)
        raise rejection

    def complete_message(self, run: RunRecord, content: str, *, attempt_id: str | None = None) -> MessageRecord:
        with self.sessions.begin() as session:
            if attempt_id is not None:
                self._require_active_attempt(session, run.id, attempt_id)
                self._require_accepting_calls(session, run.id)
            return self._conversations.add_message(session, run.conversation_id, run.id, "assistant", content)

    def save_a2ui(
        self,
        run: RunRecord,
        surface_id: str,
        payload: dict,
        *,
        attempt_id: str | None = None,
    ) -> A2UIMessageRecord:
        with self.sessions.begin() as session:
            if attempt_id is not None:
                self._require_active_attempt(session, run.id, attempt_id)
            return self._conversations.add_a2ui(session, run.conversation_id, run.id, surface_id, payload)

    def _execution_run(self, session, request: ExecutionRequest, *, starting: bool) -> RunRecord:
        check_execution_ids(request.execution_id, request.tool_call_id, request.attempt_id)
        run = self._runs.get(session, request.run_id)
        attempt = self._attempts.active(session, run.id)
        if (
            run.operation_id != request.operation_id
            or attempt is None
            or attempt.id != request.attempt_id
            or attempt.execution_snapshot_id != request.execution_snapshot_id
            or (starting and (run.status not in {"pending", "running"} or attempt.status not in {"pending", "running"}))
        ):
            raise ValueError("执行不属于当前 Attempt")
        snapshot = self._attempts.snapshot(session, attempt.execution_snapshot_id)
        scope = request.scope
        policy_authorized = snapshot is not None and (
            snapshot.policy_hash == request.policy_hash
            or self._shell_approvals.authorizes_execution(
                session,
                request,
                snapshot,
                require_unexpired=starting,
            )
        )
        if (
            snapshot is None
            or snapshot.run_id != run.id
            or not policy_authorized
            or (scope.kind, scope.id) != (snapshot.scope_kind, snapshot.scope_id)
            or (scope.kind != "expert" and scope.workspace_id != snapshot.workspace_id)
            or scope.working_root != Path(snapshot.working_root)
            or scope.runtime_home != Path(snapshot.runtime_home)
        ):
            raise ValueError("执行与当前 Snapshot 不匹配")
        return run

    def run_for_execution(self, request: ExecutionRequest) -> RunRecord:
        with self.sessions.begin() as session:
            return self._execution_run(session, request, starting=True)

    def save_execution_spools(self, request: ExecutionRequest, result: ProcessResult) -> None:
        """两个流同事务保存，绝不将迟到输出转移到重试产生的新 Attempt。"""
        with self.sessions.begin() as session:
            run = self._execution_run(session, request, starting=False)
            self._artifacts.save_execution_spools(session, run, request, result)

    def save_change_set_patch(
        self,
        run: RunRecord,
        *,
        artifact_id: str,
        attempt_id: str,
        execution_id: str,
        tool_call_id: str,
        size: int,
        content_hash: str,
        metadata: dict,
    ) -> ArtifactRecord:
        with self.sessions.begin() as session:
            attempt = session.get(RunAttemptRecord, attempt_id)
            if attempt is None or attempt.run_id != run.id:
                raise ValueError("ChangeSet Attempt 归属不符")
            return self._artifacts.save_change_set_patch(
                session,
                run,
                artifact_id=artifact_id,
                attempt_id=attempt_id,
                execution_id=execution_id,
                tool_call_id=tool_call_id,
                size=size,
                content_hash=content_hash,
                metadata=metadata,
            )

    def change_set_artifact(self, run_id: str, attempt_id: str) -> ArtifactRecord | None:
        with self.sessions() as session:
            return session.scalar(
                select(ArtifactRecord).where(
                    ArtifactRecord.run_id == run_id,
                    ArtifactRecord.attempt_id == attempt_id,
                    ArtifactRecord.root_kind == "change_set_patch",
                )
            )

    def reconcile_change_set_outcome(self, run_id: str, attempt_id: str, outcome: str) -> bool:
        with self.sessions.begin() as session:
            item = session.scalar(
                select(ArtifactRecord).where(
                    ArtifactRecord.run_id == run_id,
                    ArtifactRecord.attempt_id == attempt_id,
                    ArtifactRecord.root_kind == "change_set_patch",
                )
            )
            if item is None:
                return False
            metadata = dict(item.change_set_metadata or {})
            metadata["outcome"] = outcome
            if outcome != "succeeded":
                metadata["complete"] = False
            item.change_set_metadata = metadata
            return True

    def change_set_artifacts_for_run(self, run_id: str) -> list[ArtifactRecord]:
        with self.sessions() as session:
            return list(
                session.scalars(
                    select(ArtifactRecord)
                    .options(
                        undefer(ArtifactRecord.change_set_metadata),
                        undefer(ArtifactRecord.attempt_id),
                        undefer(ArtifactRecord.execution_id),
                        undefer(ArtifactRecord.tool_call_id),
                    )
                    .where(
                        ArtifactRecord.run_id == run_id,
                        ArtifactRecord.root_kind == "change_set_patch",
                    )
                    .order_by(ArtifactRecord.created_at)
                ).all()
            )

    def change_set_runtime_home(self, run_id: str, attempt_id: str) -> Path:
        with self.sessions() as session:
            attempt = session.get(RunAttemptRecord, attempt_id)
            if attempt is None or attempt.run_id != run_id:
                raise ValueError("ChangeSet Attempt 归属不符")
            snapshot = self._attempts.snapshot(session, attempt.execution_snapshot_id)
            if snapshot is None or not snapshot.runtime_home:
                raise ValueError("ChangeSet 运行根缺失")
            return Path(snapshot.runtime_home)

    def last_shell_start(self, run_id: str, attempt_id: str) -> dict | None:
        with self.sessions() as session:
            event = session.scalar(
                select(RunEventRecord)
                .where(
                    RunEventRecord.run_id == run_id,
                    RunEventRecord.attempt_id == attempt_id,
                    RunEventRecord.type == "tool.started",
                    RunEventRecord.payload["name"].as_string() == "shell",
                )
                .order_by(RunEventRecord.seq.desc())
                .limit(1)
            )
            return dict(event.payload) if event is not None and isinstance(event.payload, dict) else None

    def change_set_finalize_failed_exists(self, run_id: str, attempt_id: str) -> bool:
        with self.sessions() as session:
            return (
                session.scalar(
                    select(RunEventRecord.run_id)
                    .where(
                        RunEventRecord.run_id == run_id,
                        RunEventRecord.attempt_id == attempt_id,
                        RunEventRecord.type == "change_set.finalize_failed",
                    )
                    .limit(1)
                )
                is not None
            )

    def interrupted_change_set_attempts(self) -> list[tuple[RunRecord, str]]:
        """返回启动中断后仍需 ChangeSet 证据结算的 Run/Attempt；无 Shell 的由 manager 跳过。"""
        with self.sessions() as session:
            if not self._attempts.schema_available(session):
                return []
            rows = session.execute(
                select(RunRecord, RunAttemptRecord)
                .join(RunAttemptRecord, RunAttemptRecord.run_id == RunRecord.id)
                .where(
                    RunRecord.status == "interrupted",
                    RunAttemptRecord.status == "interrupted",
                )
                .order_by(RunRecord.id, RunAttemptRecord.attempt_no.desc())
            ).all()
        seen: set[str] = set()
        result: list[tuple[RunRecord, str]] = []
        for run, attempt in rows:
            if run.id in seen:
                continue
            seen.add(run.id)
            result.append((run, attempt.id))
        return result

    def save_artifact(
        self,
        run: RunRecord,
        runtime_id: str,
        name: str,
        relative_path: str,
        content_type: str,
        size: int,
        *,
        root_kind: str = "agent_home",
        content_hash: str | None = None,
        attempt_id: str | None = None,
    ) -> ArtifactRecord:
        with self.sessions.begin() as session:
            if attempt_id is not None:
                attempt = self._require_active_attempt(session, run.id, attempt_id)
            else:
                attempt = self._attempts.active(session, run.id) or self._attempts.ensure_for_run(session, run)
            artifact = self._artifacts.save(
                session,
                run,
                runtime_id,
                name,
                relative_path,
                content_type,
                size,
                root_kind=root_kind,
                content_hash=content_hash,
            )
            artifact.attempt_id = attempt.id
            return artifact

    def get_run_budget(self, run_id: str) -> dict:
        with self.sessions() as session:
            return RunBudget(self._runs.get(session, run_id)).summary()

    def _lock_budget(self, session, run_id: str) -> RunRecord:
        # 先取得写锁再读取余额，避免主调用与子调用同时通过最后一次预占。
        if self.engine.dialect.name == "sqlite":
            session.execute(text("BEGIN IMMEDIATE"))
        return self._runs.get(session, run_id)

    def reserve_budget(
        self,
        run_id: str,
        attempt_id: str,
        *,
        call_id: str,
        kind: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
    ) -> None:
        with self.sessions.begin() as session:
            run = self._lock_budget(session, run_id)
            self._require_active_attempt(session, run_id, attempt_id)
            self._require_accepting_calls(session, run_id)
            tokens = {"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": total_tokens}
            RunBudget(run).reserve(attempt_id, call_id, kind, tokens)

    def settle_budget(self, run_id: str, attempt_id: str, *, call_id: str, usage: dict | None = None) -> None:
        with self.sessions.begin() as session:
            run = self._lock_budget(session, run_id)
            # 已在途的调用允许在原 Attempt 结束后结算，不挪到新 Attempt。
            attempt = session.get(RunAttemptRecord, attempt_id)
            if attempt is None or attempt.run_id != run_id:
                raise ConflictError("execution_identity_stale", "调用不属于指定 Attempt")
            RunBudget(run).settle(attempt, call_id, usage)

    def record_usage(
        self,
        run_id: str,
        usage: dict,
        call_id: str | None = None,
        *,
        attempt_id: str | None = None,
    ) -> RunRecord:
        """把真实 usage 桶累加到 Run；无 usage 时保持 NULL，不用 0 冒充未知。"""
        with self.sessions.begin() as session:
            run = self._lock_budget(session, run_id)
            attempt = (
                self._require_active_attempt(session, run_id, attempt_id)
                if attempt_id is not None
                else self._attempts.ensure_for_run(session, run)
            )
            RunBudget(run).settle(attempt, call_id, usage, observed=True)
            return run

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

    def create_pending_approval(self, run: RunRecord, event: dict, *, attempt_id: str | None = None) -> dict:
        """写入 pending Approval 并把 Run 原子地置为等待审批。"""
        with self.sessions.begin() as session:
            if attempt_id is not None:
                attempt = self._require_active_attempt(session, run.id, attempt_id)
            else:
                attempt = self._attempts.active(session, run.id) or self._attempts.ensure_for_run(session, run)
            result = self._approvals.create_pending(session, run, event, attempt_id=attempt.id)
            approval = self._approvals.for_interrupt(session, run.id, result["approval_id"])
            self._bind_approval(session, run, attempt, approval)
            return result

    def _bind_approval(self, session, run, attempt, approval):
        calls = approval.action_payload.get("file_calls", [])
        if calls:
            ids = {call["tool_call_id"] for call in calls}
            if "" in ids or len(ids) != len(calls):
                raise ConflictError("approval_target_mismatch", "文件审批缺少唯一工具调用身份")
            _, snapshot = self._attempts.snapshot_for_attempt(session, attempt.id)
            main = self._ensure_main_invocation(session, run, attempt.id)
            for call in calls:
                self._side_effects.accept(
                    session,
                    side_effect_id=side_effect_id(run.id, attempt.id, call["tool_call_id"]),
                    run_id=run.id,
                    attempt_id=attempt.id,
                    conversation_id=run.conversation_id,
                    invocation_id=main.id,
                    tool_call_id=call["tool_call_id"],
                    tool=call["tool"],
                    action_hash=approval.action_hash,
                    action_summary=call["tool"],
                    scope_kind=snapshot.scope_kind,
                    scope_id=snapshot.scope_id,
                    config_hash=snapshot.config_hash or "",
                    runtime_revision=snapshot.runtime_revision,
                    evidence_ref=f"approval:{approval.id}",
                )
        self._attempts.sync_run_status(session, run, "waiting_for_approval")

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
            if interrupt_id is not None:
                approval = self._approvals.for_interrupt(session, run_id, interrupt_id)
                self._require_active_attempt(session, run_id, approval.attempt_id)
        if interrupt_id is None:
            raise WorkbenchError("approval_expired", "审批已过期，不能恢复")
        return interrupt_id

    def claimed_resume(self, run_id: str, interrupt_id: str | None = None) -> ClaimedResume:
        """读取本次已领取审批的恢复元数据；不向外部返回用户回答正文。"""
        with self.sessions() as session:
            result = self._approvals.claimed_resume(session, run_id, interrupt_id)
            self._require_active_attempt(session, run_id, result.attempt_id)
            return result

    def create_shell_approval(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        now=None,
    ) -> dict:
        """只为精确升级创建一次性审批；standing 命令不进入审批表。"""
        if not request.requires_approval:
            raise ShellApprovalError("shell_approval_not_required", "standing sandbox 命令不需要升级审批")
        approval = ShellApprovalRequest.create(request, context, now=now)
        with self.sessions.begin() as session:
            run = self._validate_shell_context(session, context)
            created = self._shell_approvals.create(
                session,
                approval,
                context,
                conversation_id=run.conversation_id,
                now=now,
            )
            # 审批行与 accepted 账本行同事务：受理意图本身也是持久事实。
            self._accept_shell_side_effect(
                session,
                request,
                context,
                run,
                action_hash=approval.action_hash,
                evidence_ref=f"shell_approval:{created['approval_id']}",
            )
            return created

    def release_shell_side_effect(
        self,
        session,
        request: ExecutionRequest,
        shell_request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
    ) -> ShellApprovalError | None:
        """在 Journal 的 tool.started 事务内复核、消费授权并登记唯一放行。"""
        run = self._validate_shell_context(session, context)
        if (
            (request.run_id, request.attempt_id, request.tool_call_id)
            != (context.run_id, context.attempt_id, context.tool_call_id)
            or request.command != shell_request.command
            or Path(request.cwd) != Path(shell_request.workdir).resolve(strict=False)
            or request.timeout_seconds != shell_request.timeout_ms / 1000
            or request.policy != shell_request.effective_policy(context)
        ):
            raise SideEffectError("side_effect_context_changed", "Shell 放行请求与受理动作不一致")
        if shell_request.requires_approval:
            approval = self._shell_approvals.consume_for_spawn(
                session,
                shell_request,
                context,
                expected_action_hash=expected_action_hash,
            )
            if approval is None:
                return ShellApprovalError("shell_approval_expired", "审批已过期")
            record = self._side_effects.get(session, side_effect_id(run.id, context.attempt_id, context.tool_call_id))
            if (
                record is None
                or record.action_hash != approval["action_hash"]
                or record.invocation_id != self._shell_invocation_id(session, context, run)
            ):
                raise SideEffectError("side_effect_not_accepted", "升级命令缺少匹配的受理记录")
            effect_id = record.id
        else:
            effect_id = self._accept_shell_side_effect(session, shell_request, context, run)["id"]
        RunBudget(run).reserve(
            context.attempt_id,
            f"tool:{context.attempt_id}:{context.tool_call_id}",
            "tool",
            {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        )
        self._execution_run(session, request, starting=True)
        self._side_effects.start(
            session,
            effect_id,
            evidence_ref=f"execution:{request.execution_id}",
            action_digest=file_arguments_hash({"command": request.command, "cwd": request.cwd}),
        )

    def _release_file_side_effect(
        self, session, run_id: str, attempt_id: str, payload: dict, release: FileRelease
    ) -> None:
        """真实 handler 调用前，逐项复核本轮领取身份、参数和活动主调用。"""
        run = self._runs.get(session, run_id)
        self._require_active_attempt(session, run_id, attempt_id)
        approval = self._approvals.for_interrupt(session, run_id, release.interrupt_id)
        call_id = payload.get("tool_call_id")
        tool = payload.get("name")
        call = {"tool": tool, "tool_call_id": call_id, "arguments_hash": release.arguments_hash}
        if (
            run.status != "running"
            or approval is None
            or approval.attempt_id != attempt_id
            or approval.status != "responding"
            or (approval.response or {}).get("decision") != "approve"
            or call not in approval.action_payload.get("file_calls", [])
            or approval.action_hash
            != self.approval_action_hash(
                run.id, release.interrupt_id, approval.action_payload, run.config_hash, run.runtime_revision
            )
        ):
            raise ConflictError("approval_target_mismatch", "文件调用与本轮审批不一致")
        main = self._side_effects.main_invocation(session, run.id, attempt_id, run.conversation_id)
        effect = self._side_effects.get(session, side_effect_id(run_id, attempt_id, call_id))
        if (
            main is None
            or main.status != "running"
            or effect is None
            or effect.invocation_id != main.id
            or effect.tool != tool
            or effect.action_hash != approval.action_hash
        ):
            raise ConflictError("approval_target_mismatch", "审批与文件调用不一致")
        RunBudget(run).reserve(
            attempt_id,
            f"tool:{attempt_id}:{call_id}",
            "tool",
            {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        )
        self._side_effects.start(
            session, effect.id, evidence_ref=f"tool.started:{call_id}", action_digest=release.arguments_hash
        )

    def file_side_effect_finisher(self, run_id: str, attempt_id: str, event_type: str, payload: dict):
        tool = payload.get("name")
        if tool not in HITL_TOOL_NAMES or event_type not in ("tool.completed", "tool.failed"):
            return None
        call_id = str(payload.get("tool_call_id") or "")
        if not call_id or call_id.startswith("index:"):
            return None
        unknown = tool_result_unknown(payload)
        summary = {"unknown_side_effects": bool(unknown)}
        if type(payload.get("duration_ms")) is int:
            summary["duration_ms"] = payload["duration_ms"]
        if event_type == "tool.failed":
            summary["error"] = "file_tool_failed"
        return SideEffectResult(
            run_id,
            attempt_id,
            call_id,
            tool,
            "unknown" if unknown else event_type.removeprefix("tool."),
            summary,
            "file_result_missing" if unknown else None,
            f"{event_type}:{call_id}",
        )

    def side_effect_finisher(self, request: ExecutionRequest, summary: dict):
        """工具终态与账本共享事务，只保留结果事实和引用，预览由原有事件持有。"""
        status, reason = terminal_side_effect_outcome(summary)
        evidence = {
            key: summary[key]
            for key in (
                "exit_code",
                "duration_ms",
                "timed_out",
                "cancelled",
                "unknown_side_effects",
                "output_limit_reached",
                "output_truncated",
                "artifact_ids",
                "error",
            )
            if key in summary
        }

        return SideEffectResult(
            request.run_id,
            request.attempt_id,
            request.tool_call_id,
            SHELL_TOOL_NAME,
            status,
            evidence,
            reason,
            f"tool.result:{request.execution_id}",
            request.execution_id,
        )

    def _append_side_effect_result(
        self, session, run_id, attempt_id, event_type, payload, result: SideEffectResult
    ) -> bool:
        """同事务写入首次结果。历史或重复结果只核对证据，不追加事件。"""
        if (
            result.run_id != run_id
            or result.attempt_id != attempt_id
            or payload.get("attempt_id", attempt_id) != attempt_id
            or payload.get("tool_call_id") != result.tool_call_id
            or payload.get("execution_id") != result.execution_id
            or payload.get("name", result.tool) != result.tool
            or event_type not in ("tool.completed", "tool.failed", "execution.exited")
            or (result.execution_id is None and result.evidence_ref != f"{event_type}:{result.tool_call_id}")
            or (event_type == "execution.exited" and result.summary.get("exit_code") != payload.get("exit_code"))
        ):
            raise SideEffectError("side_effect_context_changed", "事件与调用身份不匹配")
        if event_type == "execution.exited":
            check_execution_event(event_type, payload, attempt_id, durable=True)
        effect_id = side_effect_id(run_id, attempt_id, result.tool_call_id)
        record = self._side_effects.get(session, effect_id)
        if result.execution_id is None and (record is None or record.status == "accepted"):
            # 参数失败或审批拒绝没有放行事实，仅保留普通工具事件。
            return True
        if (
            record is None
            or record.tool != result.tool
            or (result.execution_id and f"execution:{result.execution_id}" not in record.evidence_refs)
        ):
            raise SideEffectError("side_effect_context_changed", "执行终态与放行记录不匹配")
        invocation = self._attempts.invocation(session, record.invocation_id)
        if (
            invocation is None
            or invocation.run_id != run_id
            or invocation.attempt_id != attempt_id
            or payload.get("invocation_id", invocation.id) != invocation.id
        ):
            raise SideEffectError("side_effect_context_changed", "执行终态与调用身份不匹配")
        if record.status != "started":
            self._side_effects.supplement(record, result)
            return False
        if invocation.status != "running":
            raise SideEffectError("side_effect_context_changed", "执行终态不属于活动调用")
        self._side_effects.finish(
            session,
            effect_id,
            status=result.status,
            result_summary=result.summary,
            unknown_reason=result.unknown_reason,
            evidence_ref=result.evidence_ref,
        )
        run = self._runs.get(session, run_id)
        attempt = session.get(RunAttemptRecord, attempt_id)
        RunBudget(run).settle_if_reserved(attempt, f"tool:{attempt_id}:{result.tool_call_id}", None)
        self._recompute_attempt_unknown(session, run_id, attempt_id)
        return True

    def _shell_invocation_id(self, session, context: ShellToolContext, run) -> str:
        if context.invocation_id is not None:
            return context.invocation_id
        assert context.main_thread_id is not None
        return self._ensure_main_invocation(session, run, context.attempt_id).id

    def _ensure_main_invocation(self, session, run, attempt_id: str):
        main = self._side_effects.main_invocation(session, run.id, attempt_id, run.conversation_id)
        if main is None:
            main = self._attempts.create_invocation(
                session,
                run_id=run.id,
                attempt_id=attempt_id,
                invocation_thread_id=run.conversation_id,
                status="running",
            )
            main.started_at = main.created_at
            RunBudget(run).reserve(
                attempt_id,
                f"invocation:{main.id}",
                "invocation",
                {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            )
        if main.status != "running":
            raise ConflictError("execution_identity_stale", "主调用已经结束")
        return main

    def _finish_main_invocation(self, session, run, attempt, status: str, error: str | None) -> None:
        main = self._side_effects.main_invocation(session, run.id, attempt.id, run.conversation_id)
        if main is not None and main.status == "running":
            main.status = status
            main.error = error
            main.updated_at = main.ended_at = iso_now()
            session.flush()
            RunBudget(run).settle_if_reserved(attempt, f"invocation:{main.id}", None)

    def _accept_shell_side_effect(
        self,
        session,
        request: ShellToolRequest,
        context: ShellToolContext,
        run,
        *,
        action_hash: str | None = None,
        evidence_ref: str | None = None,
    ) -> dict:
        if action_hash is None:
            if request.requires_approval:
                approval = ShellApprovalRequest.create(request, context)
                action_hash = approval.action_hash
            else:
                action_hash = standing_action_hash(request, context)
        record = self._side_effects.accept(
            session,
            side_effect_id=side_effect_id(context.run_id, context.attempt_id, context.tool_call_id),
            run_id=context.run_id,
            attempt_id=context.attempt_id,
            conversation_id=run.conversation_id,
            tool_call_id=context.tool_call_id,
            invocation_id=self._shell_invocation_id(session, context, run),
            tool=SHELL_TOOL_NAME,
            action_hash=action_hash,
            action_summary=shell_command_summary(request.command, context.scope)[:300],
            scope_kind=context.scope.kind,
            scope_id=context.scope.id,
            config_hash=context.snapshot.config_hash or "",
            runtime_revision=context.snapshot.runtime_revision,
            evidence_ref=evidence_ref,
        )
        return record

    def settle_side_effect(self, side_effect_id: str, *, run_id: str, settlement: SideEffectSettlement) -> dict:
        """核对归属后逐项对账，不改写调用结果。"""
        with self.sessions.begin() as session:
            run = self._runs.get(session, run_id)
            row = self._side_effects.get(session, side_effect_id)
            if row is None or row.run_id != run.id:
                raise NotFoundError("side_effect_not_found", "该 Run 下没有此调用")
            if run.status not in TERMINAL_STATUSES:
                raise ConflictError("run_not_settled", "Run 尚未结算，不能人工对账")
            try:
                record = self._side_effects.settle(session, side_effect_id, settlement)
            except SideEffectError as exc:
                error = ValidationError if exc.code == "side_effect_settlement_invalid" else ConflictError
                raise error(exc.code, exc.message) from exc
            self._recompute_attempt_unknown(session, run.id, row.attempt_id, settling=True)
            return record

    def side_effect_log_ids(self, run_id: str, effect_id: str | None) -> dict[str, str]:
        """只从已核对归属的记录取日志标识，列表可能跨多个 Attempt。"""
        with self.sessions() as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                return {}
            ids = {"operation_id": run.operation_id, "run_id": run.id, "conversation_id": run.conversation_id}
            if effect_id is not None:
                row = self._side_effects.get(session, effect_id)
                if row is not None and row.run_id == run.id:
                    ids["attempt_id"] = row.attempt_id
                    if row.invocation_id:
                        ids["invocation_id"] = row.invocation_id
            return ids

    def side_effects_for_run(self, run_id: str) -> list[dict]:
        with self.sessions() as session:
            self._runs.get(session, run_id)
            return self._side_effects.for_run(session, run_id)

    def _open_children(self, session, run, attempt_id: str):
        return [
            row
            for row in self._attempts.invocations_for_run(session, run.id)
            if row.attempt_id == attempt_id
            and row.status in ACTIVE_INVOCATION_STATUSES
            and (row.parent_invocation_id is not None or row.invocation_thread_id != run.conversation_id)
        ]

    def has_unsettled_side_effects(self, run_id: str, attempt_id: str) -> bool:
        with self.sessions() as session:
            run = self._runs.get(session, run_id)
            if self._open_children(session, run, attempt_id):
                return True
            calls, flagged = self._events.unknown_side_effect_facts(
                session, run_id, attempt_id, exclude_calls=self._side_effects.call_ids(session, run_id, attempt_id)
            )
            return bool(calls or flagged) or self._side_effects.open_unknown(
                session, run_id, attempt_id, include_started=True
            )

    def attempt_unknown_side_effects(self, attempt_id: str) -> bool:
        """待对账 unknown 的权威判定：有逐调用明细时按明细派生，旧数据沿用汇总位。"""
        with self.sessions() as session:
            attempt = session.get(RunAttemptRecord, attempt_id)
            if attempt is None:
                raise ValueError("RunAttempt 不存在")
            return bool(attempt.unknown_side_effects) or self._side_effects.open_unknown(
                session, attempt.run_id, attempt.id
            )

    def _has_interrupted_child(self, session, run, attempt_id: str) -> bool:
        return any(
            row.attempt_id == attempt_id
            and row.status == "interrupted"
            and (row.parent_invocation_id is not None or row.invocation_thread_id != run.conversation_id)
            for row in self._attempts.invocations_for_run(session, run.id)
        )

    def _recompute_attempt_unknown(self, session, run_id: str, attempt_id: str, *, settling: bool = False) -> None:
        """只有人工结算才能清除汇总位，保留未纳入逐项账本的其他工具及子调用。"""
        attempt = session.get(RunAttemptRecord, attempt_id)
        pending = self._side_effects.open_unknown(session, run_id, attempt_id)
        if settling and not pending:
            calls, flagged = self._events.unknown_side_effect_facts(
                session,
                run_id,
                attempt_id,
                exclude_calls=self._side_effects.call_ids(session, run_id, attempt_id),
            )
            pending = bool(calls or flagged) or self._has_interrupted_child(
                session, self._runs.get(session, run_id), attempt_id
            )
        if (pending or settling) and attempt.unknown_side_effects != pending:
            attempt.unknown_side_effects = pending
            attempt.updated_at = iso_now()

    def _validate_shell_context(self, session, context: ShellToolContext):
        """审批各阶段都从 Store 复核活动 Attempt、Run 状态与冻结 Snapshot。"""
        run = self._runs.get(session, context.run_id)
        if run.status not in {"pending", "running", "waiting_for_approval"}:
            raise ShellApprovalError("shell_context_invalid", "Shell 审批不属于可执行的 Run 状态")
        active = self._attempts.active(session, run.id)
        if active is None or active.id != context.attempt_id:
            raise ShellApprovalError("shell_context_invalid", "Shell 审批不属于当前活动 Attempt")
        if context.invocation_id is None and context.main_thread_id is None:
            raise ShellApprovalError("shell_context_invalid", "Shell 缺少 Invocation 或主线程身份")
        if context.main_thread_id is not None and (
            context.main_thread_id != run.conversation_id or context.invocation_id is not None
        ):
            raise ShellApprovalError("shell_context_invalid", "Shell 主线程与 Run 不匹配")
        if context.invocation_id is not None:
            invocation = self._attempts.invocation(session, context.invocation_id)
            if (
                invocation is None
                or invocation.run_id != run.id
                or invocation.attempt_id != active.id
                or invocation.status != "running"
            ):
                raise ShellApprovalError("shell_context_invalid", "Shell 不属于活动 Invocation")
        snapshot = self._attempts.snapshot(session, active.execution_snapshot_id)
        if snapshot is None or snapshot.id != context.snapshot.execution_snapshot_id:
            raise ShellApprovalError("shell_context_invalid", "Shell 审批 Snapshot 不属于当前 Attempt")
        if (
            snapshot.scope_kind != context.scope.kind
            or snapshot.scope_id != context.scope.id
            or snapshot.runtime_revision != context.snapshot.runtime_revision
            or Path(snapshot.working_root) != context.scope.working_root
            or Path(snapshot.runtime_home) != context.scope.runtime_home
            or (snapshot.config_hash and snapshot.config_hash != context.snapshot.config_hash)
            or snapshot.policy_hash != context.snapshot.policy_hash
            or (snapshot.toolchain_manifest_hash or "") != context.snapshot.toolchain_manifest_hash
        ):
            raise ShellApprovalError("shell_context_invalid", "Shell 审批与当前 ExecutionSnapshot 不一致")
        return run

    def validate_shell_context(self, context: ShellToolContext) -> str:
        """公开的 standing/审批共同上下文门禁。"""
        with self.sessions.begin() as session:
            return self._validate_shell_context(session, context).operation_id

    def reject_shell_approval(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
    ) -> dict:
        with self.sessions.begin() as session:
            self._validate_shell_context(session, context)
            return self._shell_approvals.reject(
                session,
                request,
                context,
                expected_action_hash=expected_action_hash,
            )

    def pending_shell_approval(self, run_id: str) -> dict | None:
        with self.sessions() as session:
            record = self._shell_approvals.pending_for_run(session, run_id)
            return self._shell_approvals.public(record) if record is not None else None

    def pending_shell_approval_payload(self, run_id: str) -> dict | None:
        record = self.pending_shell_approval(run_id)
        if record is None:
            return None
        payload = dict(record["payload"])
        return {
            "approval_id": record["approval_id"],
            "attempt_id": record["attempt_id"],
            "tool_call_id": record["tool_call_id"],
            "title": "允许执行 Shell 命令？",
            "description": "请审查完整脱敏命令后决定是否执行。",
            "action": "shell",
            "kind": "approval",
            "tool_name": "shell",
            "parameters": {
                "command_display": payload.get("command_display"),
                "description": payload.get("description"),
                "justification": payload.get("justification"),
                "timeout_ms": payload.get("timeout_ms"),
                "sandbox_permissions": payload.get("sandbox_permissions"),
            },
            "paths": [],
            "allowed_decisions": ["approve", "reject"],
            "action_hash": record["action_hash"],
            "expires_at": record["expires_at"],
        }

    def shell_context_for_approval(self, run_id: str, tool_call_id: str) -> ShellToolContext:
        context = self.execution_context_for_run(run_id)
        snapshot = context["snapshot"]
        data = dict(snapshot.policy or {})
        policy = SandboxPolicy(
            mode=data["mode"],
            readable_roots=tuple(Path(value) for value in data.get("readable_roots", [])),
            writable_roots=tuple(Path(value) for value in data.get("writable_roots", [])),
            network=data.get("network", "disabled"),
            env_allowlist=frozenset(data.get("env_allowlist", [])),
            additional_toolchain_roots=tuple(Path(value) for value in data.get("additional_toolchain_roots", [])),
            limits=ExecutionLimits(**dict(data.get("limits") or {})),
        )
        scope_values = {
            "working_root": Path(snapshot.working_root),
            "runtime_home": Path(snapshot.runtime_home),
            "policy": policy,
        }
        if snapshot.scope_kind == "workspace":
            scope = RuntimeScope.workspace(workspace_id=snapshot.scope_id, **scope_values)
        elif snapshot.scope_kind == "workspace_expert":
            scope = RuntimeScope.workspace_expert(
                workspace_expert_id=snapshot.scope_id,
                workspace_id=snapshot.workspace_id,
                **scope_values,
            )
        else:
            scope = RuntimeScope.expert(expert_id=snapshot.scope_id, **scope_values)
        frozen = ExecutionSnapshot.create(
            execution_snapshot_id=snapshot.id,
            scope=scope,
            runtime_revision=snapshot.runtime_revision,
            config_hash=snapshot.config_hash or "0" * 64,
            toolchain=context["toolchain"],
        )
        return ShellToolContext(
            run_id=run_id,
            attempt_id=context["attempt"].id,
            main_thread_id=context["run"].conversation_id,
            tool_call_id=tool_call_id,
            scope=scope,
            snapshot=frozen,
        )

    def decide_shell_approval_human(
        self,
        run_id: str,
        tool_call_id: str,
        decision: str,
        expected_action_hash: str,
    ) -> dict:
        context = self.shell_context_for_approval(run_id, tool_call_id)
        claimed: dict | None = None
        with self.sessions.begin() as session:
            self._validate_shell_context(session, context)
            if decision == "approve":
                claimed = self._shell_approvals.claim(
                    session,
                    None,
                    context,
                    expected_action_hash=expected_action_hash,
                )
            elif decision == "reject":
                return self._shell_approvals.reject(
                    session,
                    None,
                    context,
                    expected_action_hash=expected_action_hash,
                )
            else:
                raise ShellApprovalError("shell_approval_decision_invalid", "Shell 审批只支持 approve/reject")
        if claimed is None:
            raise ShellApprovalError("shell_approval_expired", "审批已过期")
        return claimed

    def claim_shell_approval(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
        now=None,
    ) -> dict:
        with self.sessions.begin() as session:
            self._validate_shell_context(session, context)
            claimed = self._shell_approvals.claim(
                session,
                request,
                context,
                expected_action_hash=expected_action_hash,
                now=now,
            )
        if claimed is None:
            raise ShellApprovalError("shell_approval_expired", "审批已过期")
        return claimed

    def consume_shell_approval_for_spawn(
        self,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
        now=None,
    ) -> dict:
        """spawn 前最后一跳；条件更新 consumed 保证同一审批最多启动一次。"""
        with self.sessions.begin() as session:
            self._validate_shell_context(session, context)
            consumed = self._shell_approvals.consume_for_spawn(
                session,
                request,
                context,
                expected_action_hash=expected_action_hash,
                now=now,
            )
        if consumed is None:
            raise ShellApprovalError("shell_approval_expired", "审批已过期")
        return consumed

    def shell_approval(self, run_id: str, tool_call_id: str, *, attempt_id: str | None = None) -> dict | None:
        """观测入口：给出 attempt_id 时按 Attempt 取，否则返回最近一条同名审批。"""
        with self.sessions() as session:
            record = self._shell_approvals.get(session, run_id, tool_call_id, attempt_id=attempt_id)
            if record is None:
                return None
            return {
                "approval_id": record.id,
                "run_id": record.run_id,
                "attempt_id": record.attempt_id,
                "tool_call_id": record.tool_call_id,
                "status": record.status,
                "action_hash": record.action_hash,
                "payload": dict(record.action_payload or {}),
                "expires_at": record.expires_at,
                "claimed_at": record.claimed_at,
                "consumed_at": record.consumed_at,
                "error_code": record.error_code,
            }

    def cancel_shell_approval(self, run_id: str, tool_call_id: str, *, attempt_id: str | None = None) -> int:
        with self.sessions.begin() as session:
            return self._shell_approvals.cancel_one(session, run_id, tool_call_id, attempt_id=attempt_id)

    def cancel_shell_approvals(self, run_id: str) -> int:
        with self.sessions.begin() as session:
            return self._shell_approvals.cancel(session, run_id)

    def resolve_approval(self, run_id: str, success: bool) -> None:
        with self.sessions.begin() as session:
            self._approvals.resolve(session, run_id, success)

    def cancel_pending_approvals(self, run_id: str) -> None:
        with self.sessions.begin() as session:
            self._approvals.cancel_pending(session, run_id)

    def snapshot(self, conversation_id: str) -> dict:
        with self.sessions() as session:
            conversation = self._conversations.get(session, conversation_id)
            self._conversations.attach_participants(session, [conversation])
            owner = self._conversation_owner_identity(session, conversation)
            runs = self._attempts.attach(
                session,
                self._runs.list_for_conversation(session, conversation_id),
            )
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
                    "kind": owner.scope_kind,
                    "scope_kind": owner.scope_kind,
                    "scope_id": owner.scope_id,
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
            stopping = set(session.scalars(select(RunRecord.id).where(RunRecord.status == "cancelling")))
            runs = self._runs.interrupt_active(session)
            attempt_schema = self._attempts.schema_available(session)
            interrupted_children = self._attempts.interrupt_active_invocations(session) if attempt_schema else set()
            for run in runs:
                if not attempt_schema:
                    continue
                attempt = self._attempts.active(session, run.id)
                open_calls: list[str] = []
                flagged = False
                side_effects_unknown: list[str] = []
                if attempt is not None:
                    open_calls, flagged = self._events.unknown_side_effect_facts(
                        session,
                        run.id,
                        attempt.id,
                        exclude_calls=self._side_effects.call_ids(session, run.id, attempt.id),
                    )
                    # 已放行但缺少结果证据的调用转 unknown；已受理未放行的保持 accepted。
                    side_effects_unknown = self._side_effects.mark_open_unknown(
                        session,
                        run.id,
                        attempt.id,
                        reason="host_restart_without_result",
                        evidence_ref="backend_restart",
                    )
                    self._recompute_attempt_unknown(session, run.id, attempt.id)
                active_invocations = attempt is not None and (
                    attempt.id in interrupted_children or self._has_interrupted_child(session, run, attempt.id)
                )
                unknown = bool(
                    run.id in stopping
                    or open_calls
                    or flagged
                    or active_invocations
                    or side_effects_unknown
                    or (attempt and attempt.unknown_side_effects)
                )
                if run.id in stopping:
                    error = "backend_restart: 停止资源结算未完成，请先对账"
                elif open_calls:
                    preview = ", ".join(open_calls[:8])
                    if len(open_calls) > 8:
                        preview += ", …"
                    error = f"backend_restart: unsettled_tool_calls: {preview}"
                elif flagged:
                    error = "backend_restart: runtime_reported_unknown_side_effects"
                elif side_effects_unknown:
                    error = (
                        "backend_restart: unsettled_side_effects: "
                        + ", ".join(side_effects_unknown[:8])
                        + (" …" if len(side_effects_unknown) > 8 else "")
                    )
                elif active_invocations:
                    error = "backend_restart: active_invocations: 后端重启，子调用已中断"
                else:
                    error = "backend_restart: 后端重启，运行已中断"
                run.error = error
                run.updated_at = iso_now()
                self._attempts.interrupt_run(
                    session,
                    run,
                    error,
                    unknown_side_effects=unknown,
                )
                if attempt is not None:
                    self._finish_stops(session, attempt, "interrupted")
                    if run.id in stopping:
                        self._append_terminal(session, run, attempt, {"reason": "backend_restart"})
                run.status = aggregate_run_status(item.status for item in self._attempts.for_run(session, run.id))
            self._shell_approvals.cancel_all_active(session)
            self._approvals.cancel_all_active(session)
            return len(runs)

    def settle_unknown_side_effects(
        self,
        run_id: str,
        *,
        actor: str,
        result: str,
        note: str | None = None,
    ):
        """人工结算未知副作用；结算事实写入不可变 RunEvent 后才允许 retry。"""
        clean_actor = actor.strip()
        if not clean_actor:
            raise ValidationError("settlement_actor_invalid", "结算人不能为空")
        if result not in {"no_effect", "handled", "abandoned"}:
            raise ValidationError("settlement_result_invalid", "未知的结算结果")
        with self.sessions.begin() as session:
            run = self._runs.get(session, run_id)
            attempt = self._attempts.latest(session, run.id)
            if attempt is not None and self._side_effects.open_unknown(session, run.id, attempt.id):
                # 仍有未对账明细时，禁止通过旧接口清空汇总位。
                raise ConflictError(
                    "run_side_effect_settlement_required",
                    "该 Attempt 存在逐调用副作用记录，必须逐项对账",
                )
            if attempt is None or not attempt.unknown_side_effects:
                raise ConflictError("run_no_unknown_side_effects", "该 Run 没有待结算的未知副作用")
            if run.status not in TERMINAL_STATUSES:
                raise ConflictError("run_not_settled", "Run 尚未结算，不能人工结算未知副作用")
            settled_at = iso_now()
            payload = {
                "actor": clean_actor,
                "result": result,
                "note": note,
                "settled_at": settled_at,
                "previous_error": attempt.error,
            }
            self._events.append(
                session,
                run.id,
                "run.unknown_side_effects_settled",
                payload,
                attempt_id=attempt.id,
            )
            attempt.unknown_side_effects = False
            attempt.error = f"{attempt.error or '未知副作用'}；已由 {clean_actor} 结算：{result}"
            attempt.updated_at = settled_at
            run.error = f"{run.error or '未知副作用'}；已人工结算：{result}"
            run.updated_at = settled_at
            run.status = aggregate_run_status(item.status for item in self._attempts.for_run(session, run.id))
            return run

    def durable_events(self, run_id: str, after: int) -> Iterable[RunEventRecord]:
        with self.sessions() as session:
            return self._events.durable(session, run_id, after)
