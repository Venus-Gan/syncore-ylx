from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from domain.execution import DEFAULT_RUN_STATUS


def new_id() -> str:
    return uuid.uuid4().hex


def iso_now() -> str:
    return datetime.now(UTC).isoformat()


class Base(DeclarativeBase):
    pass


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

    # 旧 agent_profiles 冻结快照；09 删除前只供迁移校验和清理，不是 Expert 列表。
    legacy_profiles: Mapped[list[LegacyProfileRecord]] = relationship(back_populates="workspace_record")


class WorkspaceRetentionRecord(Base):
    """Workspace 删除后仍需保留的 Agent Home 诊断记录。"""

    __tablename__ = "workspace_retention_records"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(String(32), index=True)
    workspace_name: Mapped[str] = mapped_column(String(120))
    workspace_root: Mapped[str] = mapped_column(Text)
    # 保留旧列名 profile_id；该记录只描述 09 删除旧 Home 时的诊断信息。
    legacy_profile_id: Mapped[str] = mapped_column("profile_id", String(32), index=True)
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


class LegacyProfileRecord(Base):
    """冻结的旧 agent_profiles 映射记录；只供迁移校验与 09 清理，不是业务 Expert 类型。"""

    __tablename__ = "agent_profiles"
    __table_args__ = (
        Index(
            "uq_default_profile_per_workspace",
            "workspace_id",
            unique=True,
            sqlite_where=text("kind = 'default'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="default")
    name: Mapped[str] = mapped_column(String(120))
    model: Mapped[str] = mapped_column(String(200))
    prompt: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    agent_home: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)

    workspace_record: Mapped[WorkspaceRecord] = relationship(back_populates="legacy_profiles", lazy="joined")

    @property
    def workspace(self) -> str:
        return self.workspace_record.root_path

    @property
    def a2ui_enabled(self) -> bool:
        return bool(self.workspace_record.a2ui_enabled)


class WorkspaceRuntimeConfigRecord(Base):
    """普通 Workspace 主 Agent 的内部执行配置，不属于 Expert。"""

    __tablename__ = "workspace_runtime_configs"
    __table_args__ = (
        UniqueConstraint("workspace_id", name="uq_workspace_runtime_configs_workspace"),
        UniqueConstraint("runtime_id", name="uq_workspace_runtime_configs_runtime_id"),
        UniqueConstraint("legacy_profile_id", name="uq_workspace_runtime_configs_legacy_profile"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    legacy_profile_id: Mapped[str] = mapped_column(String(32))
    runtime_id: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    model: Mapped[str] = mapped_column(String(200))
    prompt: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    runtime_home: Mapped[str] = mapped_column(Text)
    legacy_agent_home: Mapped[str] = mapped_column(Text)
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
    archived_at: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


class LegacyProfileExpertMapRecord(Base):
    """迁移期旧 agent_profiles 记录到新 Expert 的一一映射，只用于校验和回滚。"""

    __tablename__ = "legacy_profile_expert_map"
    __table_args__ = (UniqueConstraint("expert_id", name="uq_legacy_profile_expert_map_expert"),)

    legacy_profile_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    expert_id: Mapped[str] = mapped_column(ForeignKey("experts.id"), index=True)
    source_workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    legacy_agent_home: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)


class ConversationRecord(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # 保留旧列名 profile_id；ORM 显式命名 legacy_profile_id，只供迁移校验与 09 清理。
    legacy_profile_id: Mapped[str] = mapped_column("profile_id", ForeignKey("agent_profiles.id"), index=True)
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

    legacy_profile: Mapped[LegacyProfileRecord] = relationship(lazy="joined")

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
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    thinking: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reasoning_level: Mapped[str | None] = mapped_column(String(24), nullable=True)
    a2ui_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    runtime_revision: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    config_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=iso_now, onupdate=iso_now)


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

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # 保留旧列名 profile_id 供迁移校验；所有权看 workspace_id / expert_owner_id。
    legacy_profile_id: Mapped[str] = mapped_column("profile_id", ForeignKey("agent_profiles.id"), index=True)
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
    name: Mapped[str] = mapped_column(String(200))
    root_kind: Mapped[str] = mapped_column(String(16), default="agent_home", server_default="agent_home")
    relative_path: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(120))
    size: Mapped[int] = mapped_column(default=0)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)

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


class RunEventRecord(Base):
    __tablename__ = "run_events"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    operation_id: Mapped[str] = mapped_column(String(120))
    type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(40), default=iso_now)
