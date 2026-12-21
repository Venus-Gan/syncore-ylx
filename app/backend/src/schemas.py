from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator

from domain.execution import RunStatus


class WorkspaceDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    root_path: str
    kind: str
    a2ui_enabled: bool | None = None
    archived_at: str | None = None
    last_opened_at: str
    created_at: str
    updated_at: str


class ContextUsageDTO(BaseModel):
    available: bool = False
    max_tokens: int = 0
    used_tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    source: str = "empty"


class WorkspaceExpertConfigOverrides(BaseModel):
    """实例可覆盖的执行配置；未知字段在 schema 边界失败，运行时仍保留白名单。"""

    model_config = ConfigDict(extra="forbid")

    prompt: str | None = Field(default=None, min_length=1)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    provider_id: str | None = Field(default=None, min_length=1, max_length=64)
    thinking: bool | None = Field(default=None, strict=True)
    reasoning_level: str | None = None

    @model_serializer(mode="wrap", when_used="json")
    def serialize(self, handler):
        # 仅 JSON 响应省略空字段。请求的 Python 字典保留显式 null，交给应用层处理。
        return {key: value for key, value in handler(self).items() if value is not None}


class WorkspaceExpertDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    expert_id: str
    expert_revision: int = 1
    config_overrides: WorkspaceExpertConfigOverrides = Field(default_factory=WorkspaceExpertConfigOverrides)
    runtime_home: str
    archived_at: str | None = None
    created_at: str
    updated_at: str


class WorkspaceExpertCreate(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=32)
    expert_id: str = Field(min_length=1, max_length=32)
    config_overrides: WorkspaceExpertConfigOverrides = Field(default_factory=WorkspaceExpertConfigOverrides)


class WorkspaceExpertUpdate(BaseModel):
    config_overrides: WorkspaceExpertConfigOverrides


class ExpertDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    name: str
    description: str | None = None
    prompt: str
    provider_id: str | None
    model: str
    thinking: bool | None
    reasoning_level: str | None = None
    runtime_revision: int = 1
    agent_home: str
    archived_at: str | None = None
    created_at: str
    updated_at: str


class ExpertCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    prompt: str = Field(min_length=1)
    provider_id: str | None = Field(default=None, min_length=1, max_length=64)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    thinking: bool | None = None
    reasoning_level: str | None = None
    source_workspace_id: str | None = Field(default=None, min_length=1, max_length=32)


class ExpertUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    prompt: str | None = Field(default=None, min_length=1)
    provider_id: str | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    thinking: bool | None = None
    reasoning_level: str | None = None


class ExpertConversationCreate(BaseModel):
    title: str = Field(default="新的会话", min_length=1, max_length=200)


MemoryOwnerKind = Literal["expert", "workspace"]
MemoryActorKind = Literal["user", "runtime"]
MemoryReviewStatus = Literal["pending", "approved", "rejected"]


class MemoryCommitDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    owner_kind: MemoryOwnerKind
    owner_id: str
    source_conversation_id: str | None
    source_run_id: str | None
    source_attempt_id: str | None
    actor_kind: MemoryActorKind
    actor_id: str
    content: str
    content_hash: str
    revision: int
    review_status: MemoryReviewStatus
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


class MemoryCommitCreate(BaseModel):
    owner_kind: MemoryOwnerKind
    owner_id: str = Field(min_length=1, max_length=32)
    source_conversation_id: str | None = Field(default=None, min_length=1, max_length=32)
    source_run_id: str | None = Field(default=None, min_length=1, max_length=32)
    source_attempt_id: str | None = Field(default=None, min_length=1, max_length=32)
    actor_kind: MemoryActorKind = "user"
    actor_id: str = Field(default="local-user", min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=100_000)
    supersedes_id: str | None = Field(default=None, min_length=1, max_length=32)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=120)


class MemoryCommitReview(BaseModel):
    decision: Literal["approved", "rejected"]
    actor_kind: MemoryActorKind = "user"
    actor_id: str = Field(default="local-user", min_length=1, max_length=64)


class MemoryCommitActor(BaseModel):
    actor_kind: MemoryActorKind = "user"
    actor_id: str = Field(default="local-user", min_length=1, max_length=64)


class MemoryCommitCopy(BaseModel):
    source_owner_kind: MemoryOwnerKind
    source_owner_id: str = Field(min_length=1, max_length=32)
    target_owner_kind: MemoryOwnerKind
    target_owner_id: str = Field(min_length=1, max_length=32)
    actor_kind: MemoryActorKind = "user"
    actor_id: str = Field(default="local-user", min_length=1, max_length=64)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=120)


class WorkspaceRuntimeConfigDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    workspace_id: str
    name: str
    model: str
    provider_id: str | None
    thinking: bool | None
    reasoning_level: str | None
    prompt: str
    runtime_revision: int
    created_at: str
    updated_at: str


class WorkspaceRuntimeConfigUpdate(BaseModel):
    prompt: str | None = Field(default=None, min_length=1)
    provider_id: str | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    thinking: bool | None = None
    reasoning_level: str | None = None
    expected_revision: int | None = Field(default=None, ge=1)


class ConversationOwnerDTO(BaseModel):
    kind: Literal["workspace", "expert"]
    scope_kind: Literal["workspace", "expert"]
    scope_id: str
    workspace_id: str | None
    expert_owner_id: str | None
    name: str
    model: str
    provider_id: str | None
    thinking: bool | None
    reasoning_level: str | None
    runtime_revision: int


class ConversationParticipantDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    workspace_expert_id: str
    role: Literal["participant"]
    created_at: str
    expert_id: str
    expert_name: str
    workspace_expert_archived_at: str | None = None


class ConversationNextCompositionDTO(BaseModel):
    primary_workspace_expert_id: str | None = None
    participant_workspace_expert_ids: list[str] = Field(default_factory=list)


class ConversationParticipantCreate(BaseModel):
    workspace_expert_id: str = Field(min_length=1, max_length=32)


class ConversationNextCompositionUpdate(BaseModel):
    primary_workspace_expert_id: str | None = Field(default=None, min_length=1, max_length=32)
    participant_workspace_expert_ids: list[str] = Field(default_factory=list, max_length=100)


class ConversationDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str | None
    expert_owner_id: str | None
    title: str
    title_source: str
    provider_id: str | None = None
    model: str | None = None
    thinking: bool | None = None
    reasoning_level: str | None = None
    participants: list[ConversationParticipantDTO] = Field(default_factory=list)
    next_composition: ConversationNextCompositionDTO | None = None
    active_run_status: RunStatus | None = Field(
        default=None,
        description="当前活动 Run 的状态；没有 pending/running/waiting_for_approval/cancelling Run 时为 null。",
    )
    latest_run_status: RunStatus | None = Field(
        default=None,
        description="最近一次已结算 Run 的终态；没有终态 Run 时为 null，活动 Run 不覆盖该值。",
    )
    pending_approval_kind: Literal["approval", "question"] | None = Field(
        default=None,
        description=(
            "活动 Run 处于 waiting_for_approval 时最新待处理审批的类型："
            "approval 表示待确认操作，question 表示待回答提问；其余情况为 null。"
        ),
    )
    archived_at: str | None = None
    created_at: str
    updated_at: str


class ArchiveDTO(BaseModel):
    workspaces: list[WorkspaceDTO] = Field(default_factory=list)
    conversations: list[ConversationDTO] = Field(default_factory=list)


class ConversationCreate(BaseModel):
    title: str = Field(default="新的会话", min_length=1, max_length=200)
    workspace_id: str | None = None


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ConversationModelUpdate(BaseModel):
    provider_id: str | None = Field(default=None, min_length=1, max_length=64)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    thinking: bool | None = None
    reasoning_level: str | None = None


class WorkspaceCreate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    root_path: str = Field(min_length=1, max_length=4096)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    a2ui_enabled: bool | None = None


ProviderProtocol = Literal["openai-chat", "openai-responses", "anthropic-messages"]
ModelMetadataSource = Literal["preset", "discovered", "default", "manual"]


class ProviderModelDTO(BaseModel):
    id: str
    display_name: str = ""
    context_window: int = 0
    max_output_tokens: int = 0
    application_context_window: int = 0
    application_max_output_tokens: int = 0
    input_modalities: list[str] = Field(default_factory=list)
    thinking: bool | None = None
    reasoning_levels: list[str] = Field(default_factory=list)
    default_reasoning_level: str | None = None
    metadata_source: ModelMetadataSource = "manual"
    metadata_sources: dict[str, ModelMetadataSource] = Field(default_factory=dict)
    fetched_at: str | None = None


class ProviderDTO(BaseModel):
    id: str
    name: str
    protocol: ProviderProtocol
    base_url: str
    models_path: str | None = None
    default_headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    secret_ref: str | None = None
    secret_configured: bool = False
    models: list[ProviderModelDTO] = Field(default_factory=list)
    created_at: str
    updated_at: str


class ProviderPresetDTO(BaseModel):
    id: str
    name: str
    protocol: ProviderProtocol
    base_url: str
    models_path: str | None = None
    icon: str | None = None


class ProviderCreate(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    protocol: ProviderProtocol
    base_url: str = Field(min_length=1, max_length=2048)
    models_path: str | None = Field(default=None, max_length=512)
    default_headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    models: list[ProviderModelDTO] = Field(default_factory=list)
    credential: str | None = Field(default=None, min_length=1, max_length=8192)


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    protocol: ProviderProtocol | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=2048)
    models_path: str | None = Field(default=None, max_length=512)
    default_headers: dict[str, str] | None = None
    enabled: bool | None = None
    models: list[ProviderModelDTO] | None = None


class CredentialUpdate(BaseModel):
    secret: str = Field(min_length=1, max_length=8192)


class CredentialStatus(BaseModel):
    secret_configured: bool


class DiscoverModelsRequest(BaseModel):
    provider_id: str | None = None
    protocol: ProviderProtocol
    base_url: str = Field(min_length=1, max_length=2048)
    models_path: str | None = Field(default=None, max_length=512)
    default_headers: dict[str, str] = Field(default_factory=dict)
    api_key: str | None = Field(default=None, min_length=1, max_length=8192)


class DiscoverModelsResponse(BaseModel):
    models: list[ProviderModelDTO]
    warning: str | None = None


class SecretStoreStatusDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    backend: Literal["keychain", "file", "env", "unavailable"]
    secure: bool
    platform: str
    fallback: bool
    warning: str | None = None


class UsageDTO(BaseModel):
    input_tokens: int | None = None
    uncached_input_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    calls: int = 0


class BudgetLimitsDTO(BaseModel):
    max_model_calls: int | None = None
    max_tool_calls: int | None = None
    max_invocations: int | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None
    pricing_version: str | None = None
    repetition_version: str | None = None

    @model_serializer
    def omit_unset_limits(self) -> dict[str, Any]:
        return {key: value for key, value in self.__dict__.items() if value is not None}


class RunBudgetDTO(BaseModel):
    limits: BudgetLimitsDTO
    settled: dict[str, int] = Field(default_factory=dict)
    reserved: dict[str, int] = Field(default_factory=dict)
    coverage_gaps: list[str] = Field(default_factory=list)


class RunCompositionDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    primary_kind: Literal["workspace", "workspace_expert", "expert"]
    primary_id: str
    participant_workspace_expert_ids: list[str] = Field(default_factory=list)
    requested_revision: int = Field(ge=1)
    created_at: str
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ExecutionSnapshotDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    scope_kind: Literal["workspace", "workspace_expert", "expert"]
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
    toolchain_manifest_hash: str | None = None
    resolved_capabilities: dict[str, Any] = Field(default_factory=dict)

    @field_validator("toolchain_manifest_hash", mode="before")
    @classmethod
    def _empty_toolchain_manifest_hash_is_none(cls, value: Any) -> Any:
        """旧 Snapshot 的 DB 空串在 API 读模型统一归一为 null。"""
        return None if value == "" else value

    working_root: str
    runtime_home: str
    memory_namespace: str
    a2ui_enabled: bool
    composition: RunCompositionDTO | None = None
    created_at: str


class RunAttemptDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    execution_snapshot_id: str
    attempt_no: int
    parent_attempt_id: str | None
    status: Literal[
        "pending",
        "running",
        "waiting_for_approval",
        "succeeded",
        "failed",
        "cancelled",
        "interrupted",
    ]
    error: str | None
    usage: UsageDTO | None = None
    unknown_side_effects: bool = False
    unknown_settled_at: str | None = None
    unknown_settled_by: str | None = None
    unknown_settlement_result: Literal["no_effect", "handled", "abandoned"] | None = None
    created_at: str
    started_at: str | None
    ended_at: str | None
    updated_at: str
    snapshot: ExecutionSnapshotDTO | None = None


class RunDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    operation_id: str
    status: RunStatus
    seq: int
    error: str | None
    a2ui_enabled: bool | None = None
    reasoning_level: str | None = None
    usage: UsageDTO | None = None
    created_at: str
    updated_at: str
    composition: RunCompositionDTO | None = None
    active_attempt_id: str | None = None
    budget: RunBudgetDTO | None = None
    attempts: list[RunAttemptDTO] = Field(default_factory=list)


class RunTraceStepDTO(BaseModel):
    id: str
    seq: int
    kind: Literal["tool", "approval", "artifact"]
    title: str
    status: Literal["running", "done", "failed", "waiting"]
    started_at: str
    duration_ms: int | None = None
    detail: str | None = None


class RunInvocationDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    attempt_id: str
    parent_invocation_id: str | None
    workspace_expert_id: str | None
    invocation_thread_id: str
    status: Literal["pending", "running", "succeeded", "failed", "cancelled", "timed_out", "interrupted"]
    usage: UsageDTO | None = None
    error: str | None
    created_at: str
    started_at: str | None
    ended_at: str | None


class RunTraceCommandDTO(BaseModel):
    run_id: str
    attempt_id: str
    execution_id: str
    tool_call_id: str
    command_display: str
    status: Literal["running", "completed", "failed", "unknown"]
    exit_code: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    unknown_side_effects: bool = False
    output_limit_reached: bool = False
    duration_ms: int | None = None
    artifact_ids: list[str] = Field(default_factory=list)
    error_code: str | None = None


class RunTraceFileDTO(BaseModel):
    path: str
    status: str
    old_path: str | None = None
    binary: bool = False
    oversized: bool = False
    additions: int = 0
    deletions: int = 0


class RunTraceChangeSummaryDTO(BaseModel):
    files: int = 0
    added: int = 0
    modified: int = 0
    deleted: int = 0
    renamed: int = 0
    type_changed: int = 0
    binary: int = 0
    oversized: int = 0
    additions: int = 0
    deletions: int = 0


class RunTraceAttemptDTO(BaseModel):
    attempt_id: str
    change_set_id: str
    complete: bool
    files: list[RunTraceFileDTO] = Field(default_factory=list)


class RunTraceChangeSetDTO(BaseModel):
    artifact_id: str
    attempt_id: str
    execution_id: str
    tool_call_id: str
    complete: bool
    limitations: list[str] = Field(default_factory=list)
    history_limitations: list[str] = Field(default_factory=list)
    files: list[RunTraceFileDTO] = Field(default_factory=list)
    summary: RunTraceChangeSummaryDTO
    patch_sha256: str
    patch_size: int
    outcome: str
    attempts: list[RunTraceAttemptDTO] = Field(default_factory=list)


class RunTraceVerifiedTestDTO(BaseModel):
    tool_call_id: str
    command_display: str
    exit_code: int


class RunTraceUnverifiedDTO(BaseModel):
    reason: str
    command: RunTraceCommandDTO | None = None


class RunTraceReportDTO(BaseModel):
    status: Literal["verified", "unverified"]
    changed_files: list[RunTraceFileDTO] = Field(default_factory=list)
    verified_tests: list[RunTraceVerifiedTestDTO] = Field(default_factory=list)
    unverified: list[RunTraceUnverifiedDTO] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class RunTraceDTO(BaseModel):
    run_id: str
    status: RunStatus
    usage: UsageDTO | None = None
    started_at: str
    ended_at: str | None = None
    steps: list[RunTraceStepDTO] = Field(default_factory=list)
    invocations: list[RunInvocationDTO] = Field(default_factory=list)
    commands: list[RunTraceCommandDTO] = Field(default_factory=list)
    change_sets: list[RunTraceChangeSetDTO] = Field(default_factory=list)
    report: RunTraceReportDTO | None = None
    budget: RunBudgetDTO | None = None


class MessageDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    run_id: str | None
    role: str
    content: str
    status: str
    created_at: str


class A2UIDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    run_id: str
    surface_id: str
    payload: dict[str, Any]
    created_at: str


class ArtifactDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str | None
    expert_owner_id: str | None
    run_id: str
    attempt_id: str | None = None
    name: str
    root_kind: str | None = None
    relative_path: str
    content_type: str
    size: int
    content_hash: str | None = None
    created_at: str


class RunCreate(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    operation_id: str = Field(min_length=8, max_length=120)


class UnknownSideEffectSettlementRequest(BaseModel):
    actor: str = Field(min_length=1, max_length=120)
    result: Literal["no_effect", "handled", "abandoned"]
    note: str | None = Field(default=None, max_length=2000)


class SideEffectSettlementDTO(UnknownSideEffectSettlementRequest):
    settled_at: str
    unknown_reason: str | None


class SideEffectResultDTO(BaseModel):
    exit_code: int | None = None
    duration_ms: int | None = None
    timed_out: bool | None = None
    cancelled: bool | None = None
    unknown_side_effects: bool | None = None
    output_limit_reached: bool | None = None
    output_truncated: bool | None = None
    artifact_ids: list[str] = Field(default_factory=list)
    error: str | None = None


class SideEffectDTO(BaseModel):
    id: str
    run_id: str
    conversation_id: str
    attempt_id: str
    invocation_id: str | None
    tool_call_id: str
    tool: str
    action_hash: str
    action_summary: str
    scope_kind: str
    scope_id: str
    config_hash: str
    runtime_revision: int
    status: Literal["accepted", "started", "completed", "failed", "unknown"]
    accepted_at: str
    started_at: str | None
    ended_at: str | None
    result_summary: SideEffectResultDTO
    unknown_reason: str | None
    evidence_refs: list[str]
    settlement: SideEffectSettlementDTO | None


class RunCreateResult(BaseModel):
    run: RunDTO
    idempotent_replay: bool = False


class ConversationInputCapabilities(BaseModel):
    target_run_id: str | None
    target_attempt_id: str | None
    expected_run_seq: int | None
    queue_available: bool
    steer_available: Literal[False]
    steer_error_code: Literal["steer_unavailable"]


class ConversationInputCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["queue", "steer"]
    operation_id: str = Field(min_length=8, max_length=120)
    message: str = Field(min_length=1, max_length=20000)
    target_run_id: str = Field(min_length=1, max_length=32)
    target_attempt_id: str = Field(min_length=1, max_length=32)
    expected_run_seq: int = Field(ge=0)
    source: Literal["web", "desktop", "headless", "automation"] = "web"


class ConversationInputReceipt(BaseModel):
    id: str
    conversation_id: str
    operation_id: str
    kind: Literal["queue", "steer", "interrupt", "cancel", "retry"]
    message: str
    sequence: int
    target_run_id: str
    target_attempt_id: str
    ready_after_attempt_id: str
    expected_run_seq: int
    source: str
    status: Literal[
        "queued", "consumed", "unavailable", "cancelling", "cancelled", "interrupted", "succeeded", "failed", "accepted"
    ]
    error_code: Literal["steer_unavailable", "run_unknown_side_effects"] | None = None
    result_attempt_id: str | None = None
    consumed_run_id: str | None = None
    claimed_at: str | None = None
    consumed_at: str | None = None
    created_at: str
    updated_at: str
    idempotent_replay: bool = False


class ResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt_id: str = Field(min_length=1, max_length=32)


class RunControlRequest(ResumeRequest):
    operation_id: str | None = Field(default=None, min_length=8, max_length=120)
    expected_run_seq: int | None = Field(default=None, ge=0)
    source: Literal["web", "desktop", "headless", "automation"] = "web"


class RunControlResult(RunDTO):
    control_receipt: ConversationInputReceipt


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject", "respond"]
    answer: str | None = Field(default=None, max_length=4000)
    expected_action_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    interrupt_id: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def validate_answer(self):
        if self.decision == "respond" and not (self.answer or "").strip():
            raise ValueError("respond 决策必须提供非空 answer")
        return self


class ActionRequest(BaseModel):
    operation_id: str = Field(min_length=8, max_length=120)
    action: dict[str, Any]


class ApprovalDTO(BaseModel):
    approval_id: str
    attempt_id: str | None = None
    tool_call_id: str | None = None
    title: str
    description: str
    action: str
    kind: str | None = None
    tool_name: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    paths: list[str] = Field(default_factory=list)
    content_summary: dict[str, int] | None = None
    risk: dict[str, Any] | None = None
    allowed_decisions: list[str] = Field(default_factory=lambda: ["approve", "reject"])
    action_hash: str | None = None
    expires_at: str | None = None
    answer_chars: int | None = None


class ConversationSnapshot(BaseModel):
    owner: ConversationOwnerDTO
    conversation: ConversationDTO
    runs: list[RunDTO]
    messages: list[MessageDTO]
    a2ui_messages: list[A2UIDTO]
    artifacts: list[ArtifactDTO]
    active_run_id: str | None
    last_seq: int
    draft: str = ""
    approval: ApprovalDTO | None = None


class BootstrapResponse(BaseModel):
    workspaces: list[WorkspaceDTO]
    providers: list[ProviderDTO]
    current_workspace_id: str
    experts: list[ExpertDTO]
    conversations: list[ConversationDTO]
    snapshot: ConversationSnapshot
    runtime: str
    model: str


class ErrorPayload(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = {}


class WorkbenchErrorResponse(BaseModel):
    error: ErrorPayload


class LocalTokenResponse(BaseModel):
    token: str
