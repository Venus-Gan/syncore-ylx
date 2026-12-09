"""外层 facade 的 record -> application view 映射；不进入 application 层。"""

from __future__ import annotations

from typing import Any

from application.views import (
    A2UIView,
    ApprovalView,
    ArtifactView,
    ConversationOwnerView,
    ConversationView,
    ExpertView,
    MessageView,
    ProfileView,
    ProviderModelView,
    ProviderPresetView,
    ProviderView,
    RunTraceStepView,
    RunTraceView,
    RunView,
    SnapshotView,
    WorkspaceRuntimeConfigView,
    WorkspaceView,
)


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


def profile_view(record: Any) -> ProfileView:
    return ProfileView(
        id=record.id,
        workspace_id=record.workspace_id,
        kind=record.kind,
        name=record.name,
        model=record.model,
        provider_id=record.provider_id,
        thinking=record.thinking,
        reasoning_level=record.reasoning_level,
        prompt=record.prompt,
        workspace=record.workspace,
        agent_home=record.agent_home,
        created_at=record.created_at,
        updated_at=record.updated_at,
        runtime_revision=getattr(record, "runtime_revision", 1) or 1,
        a2ui_enabled=bool(getattr(record, "a2ui_enabled", True)),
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


def conversation_owner_view(raw: Any) -> ConversationOwnerView:
    return ConversationOwnerView(
        kind=raw["kind"],
        workspace_id=raw.get("workspace_id"),
        expert_owner_id=raw.get("expert_owner_id"),
        name=raw["name"],
        model=raw["model"],
        provider_id=raw.get("provider_id"),
        thinking=raw.get("thinking"),
        reasoning_level=raw.get("reasoning_level"),
        runtime_revision=int(raw.get("runtime_revision") or 1),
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
    )


def run_view(record: Any) -> RunView:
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


def run_trace_view(payload: dict[str, Any]) -> RunTraceView:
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
    )
