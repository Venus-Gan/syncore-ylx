"""应用层读模型与命令输入；只表达用例返回/接收的事实，不依赖传输框架。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class WorkspaceView:
    id: str
    name: str
    root_path: str
    kind: str
    a2ui_enabled: bool | None
    archived_at: str | None
    last_opened_at: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ExpertView:
    id: str
    kind: str
    name: str
    description: str | None
    prompt: str
    provider_id: str | None
    model: str
    thinking: bool | None
    reasoning_level: str | None
    runtime_revision: int
    agent_home: str
    archived_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkspaceExpertView:
    id: str
    workspace_id: str
    expert_id: str
    expert_revision: int
    config_overrides: dict[str, Any]
    runtime_home: str
    archived_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MemoryCommitView:
    id: str
    owner_kind: str
    owner_id: str
    source_conversation_id: str | None
    source_run_id: str | None
    source_attempt_id: str | None
    actor_kind: str
    actor_id: str
    content: str
    content_hash: str
    revision: int
    review_status: str
    created_at: str
    supersedes_id: str | None
    copied_from_id: str | None
    reviewed_at: str | None
    reviewed_by_kind: str | None
    reviewed_by_id: str | None
    revoked: bool
    revoked_at: str | None
    revoked_by_kind: str | None
    revoked_by_id: str | None
    deleted: bool
    deleted_at: str | None
    deleted_by_kind: str | None
    deleted_by_id: str | None


@dataclass(frozen=True)
class ConversationOwnerView:
    """一个 Conversation 的显式运行所有者；Workspace 与 Expert 二选一。"""

    kind: str
    scope_kind: str
    scope_id: str
    workspace_id: str | None
    expert_owner_id: str | None
    name: str
    model: str
    provider_id: str | None
    thinking: bool | None
    reasoning_level: str | None
    runtime_revision: int


@dataclass(frozen=True)
class WorkspaceRuntimeConfigView:
    workspace_id: str
    runtime_id: str
    name: str
    model: str
    provider_id: str | None
    thinking: bool | None
    reasoning_level: str | None
    prompt: str
    runtime_revision: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class RuntimeHomeSummary:
    runtime_id: str
    runtime_home: str


@dataclass(frozen=True)
class ConversationParticipantView:
    id: str
    conversation_id: str
    workspace_expert_id: str
    role: str
    created_at: str
    expert_id: str
    expert_name: str
    workspace_expert_archived_at: str | None


@dataclass(frozen=True)
class ConversationView:
    id: str
    workspace_id: str | None
    expert_owner_id: str | None
    title: str
    title_source: str
    provider_id: str | None
    model: str | None
    thinking: bool | None
    reasoning_level: str | None
    active_run_status: str | None
    latest_run_status: str | None
    pending_approval_kind: str | None
    archived_at: str | None
    created_at: str
    updated_at: str
    participants: list[ConversationParticipantView] = field(default_factory=list)
    next_composition: dict[str, Any] | None = None


@dataclass(frozen=True)
class ProviderModelView:
    id: str
    display_name: str = ""
    context_window: int = 0
    max_output_tokens: int = 0
    application_context_window: int = 0
    application_max_output_tokens: int = 0
    input_modalities: list[str] = field(default_factory=list)
    thinking: bool | None = None
    reasoning_levels: list[str] = field(default_factory=list)
    default_reasoning_level: str | None = None
    metadata_source: str = "manual"
    metadata_sources: dict[str, str] = field(default_factory=dict)
    fetched_at: str | None = None


# Provider 模型的读模型与写入命令共享同一内部值对象；HTTP 边界仍由
# schemas.ProviderModelDTO 校验，因此合并不改变 API/OpenAPI 语义。
ProviderModelInput = ProviderModelView


@dataclass(frozen=True)
class ProviderView:
    id: str
    name: str
    protocol: str
    base_url: str
    models_path: str | None
    default_headers: dict[str, str]
    enabled: bool
    secret_ref: str | None
    secret_configured: bool
    models: list[ProviderModelView]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ProviderPresetView:
    id: str
    name: str
    protocol: str
    base_url: str
    models_path: str | None
    icon: str | None


@dataclass(frozen=True)
class ProviderDraft:
    id: str | None
    name: str
    protocol: str
    base_url: str
    models_path: str | None
    default_headers: dict[str, str]
    enabled: bool
    models: list[ProviderModelInput]
    credential: str | None


@dataclass(frozen=True)
class ProviderDiscoveryResult:
    models: list[ProviderModelView]
    warning: str | None


@dataclass(frozen=True)
class ProviderExportView:
    payload: dict[str, Any]


@dataclass(frozen=True)
class SecretStoreStatusView:
    backend: str
    secure: bool
    platform: str
    fallback: bool
    warning: str | None


@dataclass(frozen=True)
class RunCompositionView:
    primary_kind: str
    primary_id: str
    participant_workspace_expert_ids: list[str]
    requested_revision: int
    created_at: str
    hash: str


@dataclass(frozen=True)
class ExecutionSnapshotView:
    id: str
    scope_kind: str
    scope_id: str
    workspace_id: str | None
    runtime_id: str
    provider_id: str | None
    model: str
    thinking: bool | None
    reasoning_level: str | None
    runtime_revision: int
    config_hash: str
    prompt_hash: str
    policy_hash: str
    toolchain_manifest_hash: str | None
    resolved_capabilities: dict[str, Any]
    working_root: str
    runtime_home: str
    memory_namespace: str
    a2ui_enabled: bool
    composition: RunCompositionView | None
    created_at: str


@dataclass(frozen=True)
class RunAttemptView:
    id: str
    run_id: str
    execution_snapshot_id: str
    attempt_no: int
    parent_attempt_id: str | None
    status: str
    error: str | None
    usage: dict[str, Any] | None
    unknown_side_effects: bool
    unknown_settled_at: str | None
    unknown_settled_by: str | None
    unknown_settlement_result: str | None
    created_at: str
    started_at: str | None
    ended_at: str | None
    updated_at: str
    snapshot: ExecutionSnapshotView | None = None


@dataclass(frozen=True)
class RunView:
    id: str
    conversation_id: str
    operation_id: str
    status: str
    seq: int
    error: str | None
    a2ui_enabled: bool | None
    reasoning_level: str | None
    usage: dict[str, Any] | None
    created_at: str
    updated_at: str
    composition: RunCompositionView | None = None
    active_attempt_id: str | None = None
    budget: dict[str, Any] | None = None
    attempts: list[RunAttemptView] = field(default_factory=list)


@dataclass(frozen=True)
class RunAdmissionResult:
    run: RunView
    idempotent_replay: bool


@dataclass(frozen=True)
class RunTraceStepView:
    id: str
    seq: int
    kind: str
    title: str
    status: str
    started_at: str
    duration_ms: int | None
    detail: str | None


@dataclass(frozen=True)
class RunInvocationView:
    id: str
    run_id: str
    attempt_id: str
    parent_invocation_id: str | None
    workspace_expert_id: str | None
    invocation_thread_id: str
    status: str
    usage: dict[str, Any] | None
    error: str | None
    created_at: str
    started_at: str | None
    ended_at: str | None


@dataclass(frozen=True)
class RunTraceView:
    run_id: str
    status: str
    usage: dict[str, Any] | None
    started_at: str
    ended_at: str | None
    steps: list[RunTraceStepView]
    invocations: list[RunInvocationView] = field(default_factory=list)
    commands: list[dict[str, Any]] = field(default_factory=list)
    change_sets: list[dict[str, Any]] = field(default_factory=list)
    report: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None


@dataclass(frozen=True)
class MessageView:
    id: str
    conversation_id: str
    run_id: str | None
    role: str
    content: str
    status: str
    created_at: str


@dataclass(frozen=True)
class A2UIView:
    id: str
    conversation_id: str
    run_id: str
    surface_id: str
    payload: dict[str, Any]
    created_at: str


@dataclass(frozen=True)
class ArtifactView:
    id: str
    workspace_id: str | None
    expert_owner_id: str | None
    run_id: str
    attempt_id: str | None
    name: str
    root_kind: str | None
    relative_path: str
    content_type: str
    size: int
    content_hash: str | None
    created_at: str


@dataclass(frozen=True)
class ApprovalView:
    approval_id: str
    attempt_id: str | None
    title: str
    description: str
    action: str
    kind: str | None
    tool_name: str | None
    parameters: dict[str, Any]
    paths: list[str]
    content_summary: dict[str, int] | None
    risk: dict[str, Any] | None
    allowed_decisions: list[str]
    action_hash: str | None
    expires_at: str | None
    answer_chars: int | None


@dataclass(frozen=True)
class SnapshotView:
    owner: ConversationOwnerView
    conversation: ConversationView
    runs: list[RunView]
    messages: list[MessageView]
    a2ui_messages: list[A2UIView]
    artifacts: list[ArtifactView]
    active_run_id: str | None
    last_seq: int
    draft: str
    approval: ApprovalView | None


@dataclass(frozen=True)
class BootstrapView:
    workspaces: list[WorkspaceView]
    providers: list[ProviderView]
    current_workspace_id: str
    experts: list[ExpertView]
    conversations: list[ConversationView]
    snapshot: SnapshotView
    runtime: str
    model: str


@dataclass(frozen=True)
class ArchiveView:
    workspaces: list[WorkspaceView]
    conversations: list[ConversationView]


@dataclass(frozen=True)
class ContextUsageView:
    available: bool = False
    max_tokens: int = 0
    used_tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    source: str = "empty"


@dataclass(frozen=True)
class HostHome:
    runtime_id: str
    path: Path


@dataclass(frozen=True)
class HomeFailure:
    runtime_id: str
    path: Path
    detail: str


@dataclass(frozen=True)
class ArtifactDownload:
    path: Path
    content_type: str
    filename: str
