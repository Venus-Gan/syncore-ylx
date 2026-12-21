"""外层 facade 的 record -> application view 映射；不进入 application 层。"""

from __future__ import annotations

from typing import Any

from application.views import (
    A2UIView,
    ApprovalView,
    ArtifactView,
    ConversationOwnerView,
    ConversationParticipantView,
    ConversationView,
    ExecutionSnapshotView,
    ExpertView,
    MemoryCommitView,
    MessageView,
    ProviderModelView,
    ProviderPresetView,
    ProviderView,
    RunAttemptView,
    RunCompositionView,
    RunInvocationView,
    RunTraceStepView,
    RunTraceView,
    RunView,
    SnapshotView,
    WorkspaceExpertView,
    WorkspaceRuntimeConfigView,
    WorkspaceView,
)
from domain.conversation_composition import stored_next_composition
from domain.run_composition import RunComposition


def workspace_view(record: Any) -> WorkspaceView:
    return WorkspaceView(
        id=record.id,
        name=record.name,
        root_path=record.root_path,
        kind=record.kind,
        a2ui_enabled=record.a2ui_enabled,
        archived_at=record.archived_at,
        last_opened_at=record.last_opened_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def runtime_config_view(record: Any) -> WorkspaceRuntimeConfigView:
    return WorkspaceRuntimeConfigView(
        workspace_id=record.workspace_id,
        runtime_id=record.runtime_id,
        name=record.name,
        model=record.model,
        provider_id=record.provider_id,
        thinking=record.thinking,
        reasoning_level=record.reasoning_level,
        prompt=record.prompt,
        runtime_revision=record.runtime_revision or 1,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def expert_view(record: Any) -> ExpertView:
    return ExpertView(
        id=record.id,
        kind=record.kind,
        name=record.name,
        description=record.description,
        prompt=record.prompt,
        provider_id=record.provider_id,
        model=record.model,
        thinking=record.thinking,
        reasoning_level=record.reasoning_level,
        runtime_revision=record.runtime_revision or 1,
        agent_home=record.agent_home,
        archived_at=record.archived_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def workspace_expert_view(record: Any) -> WorkspaceExpertView:
    return WorkspaceExpertView(
        id=record.id,
        workspace_id=record.workspace_id,
        expert_id=record.expert_id,
        expert_revision=record.expert_revision or 1,
        config_overrides=dict(record.config_overrides or {}),
        runtime_home=record.runtime_home,
        archived_at=record.archived_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def memory_commit_view(record: Any) -> MemoryCommitView:
    return MemoryCommitView(
        id=record.id,
        owner_kind=record.owner_kind,
        owner_id=record.owner_id,
        source_conversation_id=record.source_conversation_id,
        source_run_id=record.source_run_id,
        source_attempt_id=record.source_attempt_id,
        actor_kind=record.actor_kind,
        actor_id=record.actor_id,
        content=record.content,
        content_hash=record.content_hash,
        revision=record.revision,
        review_status=record.review_status,
        created_at=record.created_at,
        supersedes_id=record.supersedes_id,
        copied_from_id=record.copied_from_id,
        reviewed_at=record.reviewed_at,
        reviewed_by_kind=record.reviewed_by_kind,
        reviewed_by_id=record.reviewed_by_id,
        revoked=bool(record.revoked),
        revoked_at=record.revoked_at,
        revoked_by_kind=record.revoked_by_kind,
        revoked_by_id=record.revoked_by_id,
        deleted=bool(record.deleted),
        deleted_at=record.deleted_at,
        deleted_by_kind=record.deleted_by_kind,
        deleted_by_id=record.deleted_by_id,
    )


def conversation_owner_view(raw: Any) -> ConversationOwnerView:
    return ConversationOwnerView(
        kind=raw["kind"],
        scope_kind=raw["scope_kind"],
        scope_id=raw["scope_id"],
        workspace_id=raw.get("workspace_id"),
        expert_owner_id=raw.get("expert_owner_id"),
        name=raw["name"],
        model=raw["model"],
        provider_id=raw.get("provider_id"),
        thinking=raw.get("thinking"),
        reasoning_level=raw.get("reasoning_level"),
        runtime_revision=int(raw.get("runtime_revision") or 1),
    )


def conversation_participant_view(record: Any) -> ConversationParticipantView:
    return ConversationParticipantView(
        id=record.id,
        conversation_id=record.conversation_id,
        workspace_expert_id=record.workspace_expert_id,
        role=record.role,
        created_at=record.created_at,
        expert_id=record._expert_id,
        expert_name=record._expert_name,
        workspace_expert_archived_at=record._workspace_expert_archived_at,
    )


def conversation_view(record: Any) -> ConversationView:
    return ConversationView(
        id=record.id,
        workspace_id=record.workspace_id,
        expert_owner_id=record.expert_owner_id,
        title=record.title,
        title_source=record.title_source,
        provider_id=record.provider_id,
        model=record.model,
        thinking=record.thinking,
        reasoning_level=record.reasoning_level,
        active_run_status=record.active_run_status,
        latest_run_status=record.latest_run_status,
        pending_approval_kind=record.pending_approval_kind,
        archived_at=record.archived_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        participants=[conversation_participant_view(item) for item in getattr(record, "_participants", [])],
        next_composition=stored_next_composition(getattr(record, "_next_composition", None)),
    )


def composition_view(record: Any) -> RunCompositionView | None:
    value = getattr(record, "_composition_json", None) or getattr(record, "composition_json", None)
    if value is not None:
        # 0027 已持久化组合时必须严格校验；损坏行返回不可用，禁止静默回退 legacy。
        if not isinstance(value, dict):
            return None
        try:
            composition = RunComposition.from_dict(value)
        except ValueError:
            return None
    else:
        # 只有旧 schema 缺列或 0027 行为 NULL 时才按 scope 回退 legacy。
        if not getattr(record, "scope_kind", None):
            return None
        try:
            composition = RunComposition.legacy(
                scope_kind=getattr(record, "scope_kind", None),
                scope_id=getattr(record, "scope_id", None),
                requested_revision=max(1, int(getattr(record, "runtime_revision", 1) or 1)),
                created_at=str(getattr(record, "created_at", "")),
            )
        except ValueError:
            return None
    return RunCompositionView(
        primary_kind=composition.primary_kind,
        primary_id=composition.primary_id,
        participant_workspace_expert_ids=list(composition.participant_workspace_expert_ids),
        requested_revision=composition.requested_revision,
        created_at=composition.created_at,
        hash=composition.hash,
    )


def snapshot_facts_view(record: Any) -> ExecutionSnapshotView | None:
    if record is None:
        return None
    return ExecutionSnapshotView(
        id=record.id,
        scope_kind=record.scope_kind,
        scope_id=record.scope_id,
        workspace_id=record.workspace_id,
        runtime_id=record.runtime_id,
        provider_id=record.provider_id,
        model=record.model,
        thinking=record.thinking,
        reasoning_level=record.reasoning_level,
        runtime_revision=record.runtime_revision,
        config_hash=record.config_hash,
        prompt_hash=record.prompt_hash,
        policy_hash=record.policy_hash,
        toolchain_manifest_hash=getattr(record, "toolchain_manifest_hash", None) or None,
        resolved_capabilities=dict(record.resolved_capabilities or {}),
        working_root=record.working_root,
        runtime_home=record.runtime_home,
        memory_namespace=record.memory_namespace,
        a2ui_enabled=bool(record.a2ui_enabled),
        composition=composition_view(record),
        created_at=record.created_at,
    )


def run_attempt_view(record: Any) -> RunAttemptView:
    settlement = getattr(record, "_settlement", None) or {}
    return RunAttemptView(
        id=record.id,
        run_id=record.run_id,
        execution_snapshot_id=record.execution_snapshot_id,
        attempt_no=record.attempt_no,
        parent_attempt_id=record.parent_attempt_id,
        status=record.status,
        error=record.error,
        usage=record.usage,
        unknown_side_effects=bool(record.unknown_side_effects),
        unknown_settled_at=settlement.get("settled_at"),
        unknown_settled_by=settlement.get("actor"),
        unknown_settlement_result=settlement.get("result"),
        created_at=record.created_at,
        started_at=record.started_at,
        ended_at=record.ended_at,
        updated_at=record.updated_at,
        snapshot=snapshot_facts_view(getattr(record, "_snapshot", None)),
    )


def run_view(record: Any, budget: dict | None = None) -> RunView:
    return RunView(
        id=record.id,
        conversation_id=record.conversation_id,
        operation_id=record.operation_id,
        status=record.status,
        seq=record.seq,
        error=record.error,
        a2ui_enabled=record.a2ui_enabled,
        reasoning_level=record.reasoning_level,
        usage=record.usage,
        created_at=record.created_at,
        updated_at=record.updated_at,
        composition=composition_view(record),
        active_attempt_id=getattr(record, "_active_attempt_id", None),
        budget=budget,
        attempts=[run_attempt_view(item) for item in getattr(record, "_attempts", [])],
    )


def message_view(record: Any) -> MessageView:
    return MessageView(
        id=record.id,
        conversation_id=record.conversation_id,
        run_id=record.run_id,
        role=record.role,
        content=record.content,
        status=record.status,
        created_at=record.created_at,
    )


def a2ui_view(record: Any) -> A2UIView:
    return A2UIView(
        id=record.id,
        conversation_id=record.conversation_id,
        run_id=record.run_id,
        surface_id=record.surface_id,
        payload=record.payload,
        created_at=record.created_at,
    )


def artifact_view(record: Any) -> ArtifactView:
    return ArtifactView(
        id=record.id,
        workspace_id=record.workspace_id,
        expert_owner_id=record.expert_owner_id,
        run_id=record.run_id,
        attempt_id=record.__dict__.get("attempt_id"),
        name=record.name,
        root_kind=record.root_kind,
        relative_path=record.relative_path,
        content_type=record.content_type,
        size=record.size,
        content_hash=record.content_hash,
        created_at=record.created_at,
    )


def approval_view(payload: dict[str, Any] | None) -> ApprovalView | None:
    if payload is None:
        return None
    return ApprovalView(
        approval_id=str(payload.get("approval_id") or ""),
        attempt_id=payload.get("attempt_id"),
        title=str(payload.get("title") or ""),
        description=str(payload.get("description") or ""),
        action=str(payload.get("action") or ""),
        kind=payload.get("kind"),
        tool_name=payload.get("tool_name"),
        parameters=dict(payload.get("parameters") or {}),
        paths=list(payload.get("paths") or []),
        content_summary=payload.get("content_summary"),
        risk=payload.get("risk"),
        allowed_decisions=list(payload.get("allowed_decisions") or ["approve", "reject"]),
        action_hash=payload.get("action_hash"),
        expires_at=payload.get("expires_at"),
        answer_chars=payload.get("answer_chars"),
    )


def snapshot_view(raw: dict[str, Any]) -> SnapshotView:
    return SnapshotView(
        owner=conversation_owner_view(raw["owner"]),
        conversation=conversation_view(raw["conversation"]),
        runs=[run_view(item) for item in raw.get("runs") or []],
        messages=[message_view(item) for item in raw.get("messages") or []],
        a2ui_messages=[a2ui_view(item) for item in raw.get("a2ui_messages") or []],
        artifacts=[artifact_view(item) for item in raw.get("artifacts") or []],
        active_run_id=raw.get("active_run_id"),
        last_seq=int(raw.get("last_seq") or 0),
        draft=str(raw.get("draft") or ""),
        approval=approval_view(raw.get("approval")),
    )


def provider_model_view(value: Any) -> ProviderModelView:
    payload = value.to_dict() if hasattr(value, "to_dict") else value
    return ProviderModelView(
        id=str(payload.get("id") or ""),
        display_name=str(payload.get("display_name") or ""),
        context_window=int(payload.get("context_window") or 0),
        max_output_tokens=int(payload.get("max_output_tokens") or 0),
        application_context_window=int(payload.get("application_context_window") or 0),
        application_max_output_tokens=int(payload.get("application_max_output_tokens") or 0),
        input_modalities=[str(item) for item in payload.get("input_modalities") or []],
        thinking=payload.get("thinking") if isinstance(payload.get("thinking"), bool) else None,
        reasoning_levels=[str(item) for item in payload.get("reasoning_levels") or []],
        default_reasoning_level=payload.get("default_reasoning_level"),
        metadata_source=str(payload.get("metadata_source") or "manual"),
        metadata_sources={str(k): str(v) for k, v in (payload.get("metadata_sources") or {}).items()},
        fetched_at=payload.get("fetched_at"),
    )


def provider_view(record: Any, service: Any) -> ProviderView:
    payload = record.to_dict()
    payload["default_headers"] = service.public_headers(record)
    bundle = service.secret_bundle(record.id)
    return ProviderView(
        id=str(payload["id"]),
        name=str(payload["name"]),
        protocol=str(payload["protocol"]),
        base_url=str(payload["base_url"]),
        models_path=payload.get("models_path"),
        default_headers=dict(payload.get("default_headers") or {}),
        enabled=bool(payload.get("enabled", True)),
        secret_ref=payload.get("secret_ref"),
        secret_configured=bool(bundle.get("api_key")),
        models=[provider_model_view(item) for item in payload.get("models") or []],
        created_at=str(payload["created_at"]),
        updated_at=str(payload["updated_at"]),
    )


def provider_preset_view(payload: dict[str, Any]) -> ProviderPresetView:
    return ProviderPresetView(
        id=str(payload["id"]),
        name=str(payload["name"]),
        protocol=str(payload["protocol"]),
        base_url=str(payload["base_url"]),
        models_path=payload.get("models_path"),
        icon=payload.get("icon"),
    )


def run_trace_view(payload: dict[str, Any], budget: dict | None = None) -> RunTraceView:
    return RunTraceView(
        run_id=str(payload["run_id"]),
        status=str(payload["status"]),
        usage=payload.get("usage"),
        started_at=str(payload["started_at"]),
        ended_at=payload.get("ended_at"),
        steps=[
            RunTraceStepView(
                id=str(item["id"]),
                seq=int(item["seq"]),
                kind=str(item["kind"]),
                title=str(item["title"]),
                status=str(item["status"]),
                started_at=str(item["started_at"]),
                duration_ms=item.get("duration_ms"),
                detail=item.get("detail"),
            )
            for item in payload.get("steps") or []
        ],
        invocations=[
            RunInvocationView(
                id=str(item["id"]),
                run_id=str(item["run_id"]),
                attempt_id=str(item["attempt_id"]),
                parent_invocation_id=item.get("parent_invocation_id"),
                workspace_expert_id=item.get("workspace_expert_id"),
                invocation_thread_id=str(item["invocation_thread_id"]),
                status=str(item["status"]),
                usage=item.get("usage"),
                error=item.get("error"),
                created_at=str(item["created_at"]),
                started_at=item.get("started_at"),
                ended_at=item.get("ended_at"),
            )
            for item in payload.get("invocations") or []
        ],
        commands=payload.get("commands") or [],
        change_sets=payload.get("change_sets") or [],
        report=payload.get("report"),
        budget=budget,
    )
