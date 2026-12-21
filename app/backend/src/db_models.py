from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    event,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, object_session, relationship

from domain.execution import DEFAULT_RUN_STATUS


def new_id() -> str:
    return uuid.uuid4().hex


def iso_now() -> str:
    return datetime.now(UTC).isoformat()


class Base(DeclarativeBase):
    pass


def _loaded_composition(record, table: str) -> dict | None:
    """只在 0027 列存在时按需读取；旧 schema 不因 ORM 查询失败。"""

    if "_composition_json" in record.__dict__:
        return record.__dict__["_composition_json"]
    session = object_session(record)
    if session is None:
        return None
    columns = {item["name"] for item in inspect(session.connection()).get_columns(table)}
    if "composition_json" not in columns:
        record._composition_json = None
        return None
    raw = session.execute(
        text(f"SELECT composition_json FROM {table} WHERE id = :id"),
        {"id": record.id},
    ).scalar()
    if raw is None:
        record._composition_json = None
    elif isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {}
        record._composition_json = parsed if isinstance(parsed, dict) else {}
    else:
        record._composition_json = raw if isinstance(raw, dict) else {}
    return record._composition_json


class WorkspaceRecord(Base):
    __tablename__ = "workspaces"
    __table_args__ = (UniqueConstraint("root_path", name="uq_workspaces_root_path"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    root_path: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), default="user")
    a2ui_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    archived_at: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    last_opened_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class WorkspaceRetentionRecord(Base):
    """Workspace 删除后仍需保留的 Agent Home 诊断记录。"""

    __tablename__ = "workspace_retention_records"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(String(32), index=True)
    workspace_name: Mapped[str] = mapped_column(String(120))
    workspace_root: Mapped[str] = mapped_column(Text)
    runtime_id: Mapped[str] = mapped_column(String(32), index=True)
    agent_home: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(80))
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)


class ProviderAccountRecord(Base):
    """Provider 的权威配置；密钥只保留 secret_ref，不保存明文。"""

    __tablename__ = "provider_accounts"
    __table_args__ = (UniqueConstraint("secret_ref", name="uq_provider_accounts_secret_ref"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    protocol: Mapped[str] = mapped_column(String(32))
    base_url: Mapped[str] = mapped_column(Text)
    models_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    default_headers: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    secret_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)

    models: Mapped[list[ProviderModelRecord]] = relationship(
        back_populates="provider",
        cascade="all, delete-orphan",
        order_by="ProviderModelRecord.position",
    )


class ProviderModelRecord(Base):
    """模型元数据；0/null/空列表表示上游未提供，不使用伪造默认值。"""

    __tablename__ = "provider_models"
    __table_args__ = (Index("ix_provider_models_provider_id", "provider_id"),)

    provider_id: Mapped[str] = mapped_column(
        ForeignKey("provider_accounts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    position: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    display_name: Mapped[str] = mapped_column(String(200), default="")
    context_window: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    max_output_tokens: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    application_context_window: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    application_max_output_tokens: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    input_modalities: Mapped[list] = mapped_column(JSON, default=list)
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_levels: Mapped[list] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    default_reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    metadata_source: Mapped[str] = mapped_column(String(24), default="manual", server_default="manual")
    metadata_sources: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    fetched_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    provider: Mapped[ProviderAccountRecord] = relationship(back_populates="models")


class ProviderConfigImportRecord(Base):
    """旧 YAML 一次性导入标记；成功后才停止读取旧文件。"""

    __tablename__ = "provider_config_imports"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    source_path: Mapped[str] = mapped_column(Text)
    source_hash: Mapped[str] = mapped_column(String(64), unique=True)
    backup_path: Mapped[str] = mapped_column(Text)
    provider_count: Mapped[int] = mapped_column(default=0)
    imported_at: Mapped[str] = mapped_column(String(40), default=iso_now)


class WorkspaceRuntimeConfigRecord(Base):
    """普通 Workspace 主 Agent 的内部执行配置，不属于 Expert。"""

    __tablename__ = "workspace_runtime_configs"
    __table_args__ = (
        UniqueConstraint("workspace_id", name="uq_workspace_runtime_configs_workspace"),
        UniqueConstraint("runtime_id", name="uq_workspace_runtime_configs_runtime_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    runtime_id: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    model: Mapped[str] = mapped_column(String(200))
    prompt: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    runtime_home: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class ExpertRecord(Base):
    """用户可管理的 Expert；旧 default Profile 冻结记录不进入本表。"""

    __tablename__ = "experts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(16), default="custom", server_default="custom")
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str] = mapped_column(String(200))
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    agent_home: Mapped[str] = mapped_column(Text)
    source_workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id"),
        nullable=True,
        index=True,
    )
    working_root: Mapped[str | None] = mapped_column(Text, nullable=True)
    archived_at: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class WorkspaceExpertRecord(Base):
    """Expert 在 Workspace 内的参与实例；只持有执行状态，不拥有长期记忆。"""

    __tablename__ = "workspace_experts"
    __table_args__ = (
        CheckConstraint(
            "expert_revision >= 1",
            name="ck_workspace_experts_revision",
        ),
        Index(
            "uq_workspace_experts_active_pair",
            "workspace_id",
            "expert_id",
            unique=True,
            sqlite_where=text("archived_at IS NULL"),
        ),
        Index("ix_workspace_experts_workspace_archived", "workspace_id", "archived_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
    )
    expert_id: Mapped[str] = mapped_column(
        ForeignKey("experts.id", ondelete="RESTRICT"),
        index=True,
    )
    expert_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    pinned_config: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    config_overrides: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    runtime_home: Mapped[str] = mapped_column(Text)
    archived_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class ConversationParticipantRecord(Base):
    """Workspace Conversation 与 WorkspaceExpert 的参与关系；不表达所有权。"""

    __tablename__ = "conversation_participants"
    __table_args__ = (
        Index(
            "uq_conversation_participants_pair",
            "conversation_id",
            "workspace_expert_id",
            unique=True,
        ),
        CheckConstraint("role = 'participant'", name="ck_conversation_participants_role"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
    )
    workspace_expert_id: Mapped[str] = mapped_column(
        ForeignKey("workspace_experts.id", ondelete="CASCADE"),
        index=True,
    )
    role: Mapped[str] = mapped_column(String(24), default="participant")
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)


class ConversationRecord(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint(
            "(workspace_id IS NULL) != (expert_owner_id IS NULL)",
            name="ck_conversations_exactly_one_owner",
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id"),
        nullable=True,
        index=True,
    )
    expert_owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("experts.id"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), default="新的会话")
    title_source: Mapped[str] = mapped_column(String(16), default="auto")
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    archived_at: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)

    # 0016 测试与过渡调用方仍使用影子属性名；读写均落到真实所有权列。
    @property
    def ownership_workspace_id(self) -> str | None:
        return self.workspace_id

    @property
    def ownership_expert_owner_id(self) -> str | None:
        return self.expert_owner_id

    @property
    def active_run_status(self) -> str | None:
        return getattr(self, "_active_run_status", None)

    @property
    def latest_run_status(self) -> str | None:
        return getattr(self, "_latest_run_status", None)

    @property
    def pending_approval_kind(self) -> str | None:
        return getattr(self, "_pending_approval_kind", None)


class RunRecord(Base):
    __tablename__ = "runs"
    __table_args__ = (
        UniqueConstraint("conversation_id", "operation_id", name="uq_run_operation"),
        Index(
            "uq_active_run_per_conversation",
            "conversation_id",
            unique=True,
            sqlite_where=text("status IN ('pending', 'running', 'waiting_for_approval', 'cancelling')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    operation_id: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(32), default=DEFAULT_RUN_STATUS, index=True)
    seq: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    workspace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    runtime_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scope_kind: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    scope_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    a2ui_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    usage_ledger: Mapped[dict | None] = mapped_column("usage", JSON, nullable=True)
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    config_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)

    @property
    def usage(self) -> dict | None:
        """旧行仍按原用量读取，内部预算和调用身份不进入用量投影。"""
        return {k: v for k, v in (self.usage_ledger or {}).items() if k != "_budget"} or None

    @property
    def composition_json(self) -> dict | None:
        """0027 组合列按需读取，不进入旧 schema 的 ORM 查询。"""
        return _loaded_composition(self, "runs")


class ExecutionSnapshotRecord(Base):
    """一次 Attempt 的不可变执行事实；模型与策略只在这里保存。"""

    __tablename__ = "execution_snapshots"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    scope_kind: Mapped[str] = mapped_column(String(16))
    scope_id: Mapped[str] = mapped_column(String(32))
    workspace_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    runtime_id: Mapped[str] = mapped_column(String(32))
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str] = mapped_column(String(200))
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    config_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    system_prompt: Mapped[str] = mapped_column(Text, default="", server_default="")
    prompt_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    policy_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    policy: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    resolved_capabilities: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    working_root: Mapped[str] = mapped_column(Text, default="", server_default="")
    runtime_home: Mapped[str] = mapped_column(Text, default="", server_default="")
    memory_namespace: Mapped[str] = mapped_column(String(160), default="", server_default="")
    a2ui_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    # 0031：完整 Host 审计 grant 与派生 hash；旧 Snapshot 保持 NULL/空串。
    toolchain: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    toolchain_manifest_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)

    @property
    def composition_json(self) -> dict | None:
        return _loaded_composition(self, "execution_snapshots")


class RunAttemptRecord(Base):
    """Run 的一次实际执行；execution_snapshot_id 是唯一执行快照引用。"""

    __tablename__ = "run_attempts"
    __table_args__ = (
        UniqueConstraint("run_id", "attempt_no", name="uq_run_attempt_number"),
        UniqueConstraint("execution_snapshot_id", name="uq_run_attempt_snapshot"),
        Index(
            "uq_active_attempt_per_run",
            "run_id",
            unique=True,
            sqlite_where=text("status IN ('pending', 'running', 'waiting_for_approval')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    execution_snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("execution_snapshots.id", ondelete="RESTRICT"),
        index=True,
    )
    attempt_no: Mapped[int] = mapped_column(default=1)
    parent_attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("run_attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    unknown_side_effects: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ended_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class AgentInvocationRecord(Base):
    """Run 内的 Agent 主子调用事实；首版不创建侧栏 Conversation。"""

    __tablename__ = "agent_invocations"
    __table_args__ = (
        Index("ix_agent_invocations_run_attempt", "run_id", "attempt_id"),
        Index("ix_agent_invocations_thread", "invocation_thread_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("run_attempts.id", ondelete="CASCADE"), index=True)
    parent_invocation_id: Mapped[str | None] = mapped_column(
        ForeignKey("agent_invocations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    workspace_expert_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    invocation_thread_id: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ended_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class MemoryCommitRecord(Base):
    """Expert/Workspace 的显式长期记忆提交；WorkspaceExpert 不能成为 owner。"""

    __tablename__ = "memory_commits"
    __table_args__ = (
        CheckConstraint("owner_kind IN ('expert', 'workspace')", name="ck_memory_commits_owner_kind"),
        CheckConstraint("actor_kind IN ('user', 'runtime')", name="ck_memory_commits_actor_kind"),
        CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected')",
            name="ck_memory_commits_review_status",
        ),
        CheckConstraint("revision >= 1", name="ck_memory_commits_revision"),
        UniqueConstraint(
            "owner_kind",
            "owner_id",
            "revision",
            name="uq_memory_commits_owner_revision",
        ),
        Index(
            "uq_memory_commits_idempotency",
            "owner_kind",
            "owner_id",
            "idempotency_key",
            unique=True,
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_memory_commits_copy_target",
            "copied_from_id",
            "owner_kind",
            "owner_id",
            unique=True,
            sqlite_where=text("copied_from_id IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index("ix_memory_commits_owner_created", "owner_kind", "owner_id", "created_at"),
        Index("ix_memory_commits_owner_review", "owner_kind", "owner_id", "review_status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    owner_kind: Mapped[str] = mapped_column(String(16))
    owner_id: Mapped[str] = mapped_column(String(32))
    source_conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    source_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    source_attempt_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    actor_kind: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int]
    review_status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    supersedes_id: Mapped[str | None] = mapped_column(
        ForeignKey("memory_commits.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    copied_from_id: Mapped[str | None] = mapped_column(
        ForeignKey("memory_commits.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reviewed_by_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reviewed_by_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revoked_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    revoked_by_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    revoked_by_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deleted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    deleted_by_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    deleted_by_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    @property
    def revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def deleted(self) -> bool:
        return self.deleted_at is not None


class MessageRecord(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), nullable=True, index=True)
    role: Mapped[str] = mapped_column(String(24))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="completed")
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)


class A2UIMessageRecord(Base):
    __tablename__ = "a2ui_messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    surface_id: Mapped[str] = mapped_column(String(120))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)


class ArtifactRecord(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        CheckConstraint(
            "(workspace_id IS NULL) != (expert_owner_id IS NULL)",
            name="ck_artifacts_exactly_one_owner",
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id"),
        nullable=True,
        index=True,
    )
    expert_owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("experts.id"),
        nullable=True,
        index=True,
    )
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("run_attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        deferred=True,
    )
    name: Mapped[str] = mapped_column(String(200))
    root_kind: Mapped[str] = mapped_column(String(16), default="agent_home", server_default="agent_home")
    # 0030 扩展列；旧库只读投影不能依赖这些列存在。
    execution_id: Mapped[str | None] = mapped_column(String(128), deferred=True)
    tool_call_id: Mapped[str | None] = mapped_column(String(128), deferred=True)
    stream: Mapped[str | None] = mapped_column(String(6), deferred=True)
    observed_bytes: Mapped[int | None] = mapped_column(deferred=True)
    artifact_truncated: Mapped[bool | None] = mapped_column(deferred=True)
    # 0033：change_set_patch 的持久文件列表、摘要、baseline 与 limitations。
    change_set_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True, deferred=True)
    relative_path: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(120))
    size: Mapped[int] = mapped_column(default=0)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)

    @property
    def complete(self) -> bool | None:
        """只反映原始文件完整性，不依赖预览是否截断；旧产物没有此事实。"""
        if self.root_kind != "execution_spool" or self.artifact_truncated is None:
            return None
        return not self.artifact_truncated

    @property
    def ownership_workspace_id(self) -> str | None:
        return self.workspace_id

    @property
    def ownership_expert_owner_id(self) -> str | None:
        return self.expert_owner_id


class ApprovalRecord(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        UniqueConstraint("run_id", "interrupt_id", name="uq_approval_interrupt"),
        Index("ix_approvals_pending_run", "run_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("run_attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        deferred=True,
    )
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    interrupt_id: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16), default="approval")
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(String(120), default="tool_call")
    action_hash: Mapped[str] = mapped_column(String(64))
    action_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    risk: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    checkpoint: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True, deferred=True)
    decision_kind: Mapped[str] = mapped_column(String(24), default="approval", server_default="approval")
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    allowed_decisions: Mapped[list] = mapped_column(JSON, default=lambda: ["approve", "reject"])
    config_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)
    expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resolved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ShellApprovalRecord(Base):
    """一次性 Shell 升级审批；payload 保存完整脱敏命令与哈希事实，原始秘密不入库。"""

    __tablename__ = "shell_approvals"
    __table_args__ = (
        UniqueConstraint("run_id", "attempt_id", "tool_call_id", name="uq_shell_approval_attempt_call"),
        Index("ix_shell_approvals_pending_run", "run_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("run_attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        deferred=True,
    )
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    tool_call_id: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    action_hash: Mapped[str] = mapped_column(String(64))
    action_payload: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[str] = mapped_column(String(40))
    claimed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    consumed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resolved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class SideEffectRecord(Base):
    """逐调用副作用账本；Host DB 是放行、结果与对账的唯一控制事实源。"""

    __tablename__ = "side_effects"
    __table_args__ = (
        UniqueConstraint("run_id", "attempt_id", "tool_call_id", name="uq_side_effect_call"),
        Index("ix_side_effects_open_run", "run_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("run_attempts.id", ondelete="CASCADE"), index=True)
    invocation_id: Mapped[str | None] = mapped_column(
        ForeignKey("agent_invocations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    tool_call_id: Mapped[str] = mapped_column(String(128))
    tool: Mapped[str] = mapped_column(String(32), default="shell")
    action_hash: Mapped[str] = mapped_column(String(64))
    action_summary: Mapped[str] = mapped_column(Text, default="")
    scope_kind: Mapped[str] = mapped_column(String(32))
    scope_id: Mapped[str] = mapped_column(String(32))
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="accepted", index=True)
    accepted_at: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ended_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    result_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    config_hash: Mapped[str] = mapped_column(String(64), default="")
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    unknown_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    settlement: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class QueuedInputRecord(Base):
    """持久控制输入及其最终回执；Queue 本身不是活动 Run。"""

    __tablename__ = "queued_inputs"
    __table_args__ = (
        UniqueConstraint("conversation_id", "operation_id", name="uq_queued_input_operation"),
        UniqueConstraint("conversation_id", "sequence", name="uq_queued_input_sequence"),
        Index("ix_queued_inputs_fifo", "conversation_id", "status", "sequence"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    operation_id: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
    sequence: Mapped[int] = mapped_column()
    target_run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    # 会话、工作区和专家的永久清理都先删除 Run 或 Attempt，再删除会话。
    target_attempt_id: Mapped[str] = mapped_column(ForeignKey("run_attempts.id", ondelete="CASCADE"), index=True)
    # 原始目标保持不变，只有前一条消费事务能转交下一次自动投递权。
    ready_after_attempt_id: Mapped[str] = mapped_column(ForeignKey("run_attempts.id"))
    expected_run_seq: Mapped[int] = mapped_column()
    source: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consumed_run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    claimed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    consumed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class RunEventRecord(Base):
    __tablename__ = "run_events"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("run_attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        deferred=True,
    )
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    operation_id: Mapped[str] = mapped_column(String(120))
    type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)


@event.listens_for(RunRecord, "load")
def _load_run_composition(target, context) -> None:
    del context
    _loaded_composition(target, "runs")


@event.listens_for(ExecutionSnapshotRecord, "load")
def _load_snapshot_composition(target, context) -> None:
    del context
    _loaded_composition(target, "execution_snapshots")
