from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Literal

import yaml
from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import TypeAdapter

from artifacts import resolve_artifact_path
from db_models import ArtifactRecord
from errors import ConflictError, WorkbenchError
from profile_view import effective_profile
from providers import ProviderModel, ProviderRecord, ProviderService
from run_trace import build_run_trace
from schemas import (
    ActionRequest,
    ApprovalRequest,
    ArchiveDTO,
    BootstrapResponse,
    ContextUsageDTO,
    ConversationCreate,
    ConversationDTO,
    ConversationModelUpdate,
    ConversationSnapshot,
    ConversationUpdate,
    CredentialStatus,
    CredentialUpdate,
    DiscoverModelsRequest,
    DiscoverModelsResponse,
    LocalTokenResponse,
    ProfileDTO,
    ProfileUpdate,
    ProviderCreate,
    ProviderDTO,
    ProviderModelDTO,
    ProviderPresetDTO,
    ProviderUpdate,
    RunCreate,
    RunCreateResult,
    RunDTO,
    RunTraceDTO,
    SecretStoreStatusDTO,
    WorkspaceCreate,
    WorkspaceDTO,
    WorkspaceUpdate,
)
from system_open import choose_directory, reveal_directory

WORKSPACE_PICK_ROUTE = "/workbench/workspaces/pick"
WORKSPACE_PICK_PATH = "/api" + WORKSPACE_PICK_ROUTE

router = APIRouter()
logger = logging.getLogger("syncore.workbench.api")


LOCAL_CLIENTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def require_local_request(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in LOCAL_CLIENTS:
        raise WorkbenchError("local_action_forbidden", "只能从本机执行本地操作", 403)


def as_dto(model, value):
    return TypeAdapter(model).validate_python(value)


def snapshot_response(request: Request, conversation_id: str) -> ConversationSnapshot:
    raw = request.app.state.store.snapshot(conversation_id)
    raw = request.app.state.coordinator.apply_snapshot(raw)
    return as_dto(ConversationSnapshot, raw)


def provider_dto(service: ProviderService, record: ProviderRecord) -> dict:
    payload = record.to_dict()
    payload["default_headers"] = service.public_headers(record)
    bundle = service.secret_bundle(record.id)
    return {
        **payload,
        "secret_configured": bool(bundle.get("api_key")),
    }


@router.get("/workbench/runs/{run_id}/trace", response_model=RunTraceDTO)
def run_trace(run_id: str, request: Request):
    store = request.app.state.store
    run = store.get_run(run_id)
    return build_run_trace(run, list(store.durable_events(run_id, 0)))


def provider_models(values: list[ProviderModelDTO]) -> list[ProviderModel]:
    return [ProviderModel.from_dict(item.model_dump()) for item in values]


def provider_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", value.strip().lower()).strip(".-_")
    return slug[:64] or "provider"


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/workbench/local-token", response_model=LocalTokenResponse)
def local_token(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return LocalTokenResponse(token=request.app.state.local_security.token)


@router.get("/workbench/bootstrap", response_model=BootstrapResponse)
def bootstrap(request: Request):
    store = request.app.state.store
    workspaces = request.app.state.workspaces.list()
    current_workspace_id = request.app.state.workspaces.current_id()
    profiles = store.list_profiles()
    conversations = store.list_conversations()
    current_conversation = next(
        (item for item in conversations if item.workspace_id == current_workspace_id),
        None,
    )
    if current_conversation is None:
        current_conversation = store.create_conversation(current_workspace_id, "新的会话")
        conversations = store.list_conversations()
    snapshot = snapshot_response(request, current_conversation.id)
    return {
        "workspaces": workspaces,
        "providers": [provider_dto(request.app.state.providers, item) for item in request.app.state.providers.list()],
        "current_workspace_id": current_workspace_id,
        "profiles": profiles,
        "conversations": conversations,
        "snapshot": snapshot,
        "runtime": request.app.state.settings.runtime,
        "model": snapshot.profile.model,
    }


@router.get("/workbench/profiles", response_model=list[ProfileDTO])
def profiles(request: Request):
    return request.app.state.store.list_profiles()


@router.patch("/workbench/profiles/{profile_id}", response_model=ProfileDTO)
async def update_profile(profile_id: str, body: ProfileUpdate, request: Request):
    fields = body.model_fields_set
    provider_set = "provider_id" in fields
    provider_id = body.provider_id
    model = body.model
    thinking_set = "thinking" in fields
    coordinator = request.app.state.coordinator
    async with coordinator.locked_profiles({profile_id}):
        if provider_set:
            if provider_id is None:
                model = model or request.app.state.settings.openai_model
            request.app.state.providers.validate_binding(provider_id, model)
        current = request.app.state.store.get_profile(profile_id)
        next_provider = provider_id if provider_set else current.provider_id
        next_model = model or current.model
        next_level = body.reasoning_level if "reasoning_level" in fields else current.reasoning_level
        if next_provider is not None:
            request.app.state.providers.validate_reasoning_level(next_provider, next_model, next_level)
        profile = request.app.state.store.update_profile(
            profile_id,
            body.name,
            body.prompt,
            provider_id,
            model,
            provider_set,
            body.thinking,
            thinking_set,
            next_level,
            "reasoning_level" in fields,
        )
        # 模型/thinking 选择是请求级覆盖；只有名称与提示词会改变 Runtime 配置。
        if body.name is not None or body.prompt is not None:
            await coordinator.runtime.reconfigure(profile)
        return profile


@router.get("/workbench/conversations", response_model=list[ConversationDTO])
def conversations(request: Request, profile_id: str | None = None, archived: bool = False):
    return request.app.state.store.list_conversations(profile_id, archived=archived)


@router.get("/workbench/workspaces", response_model=list[WorkspaceDTO])
def workspaces(request: Request, archived: bool = False):
    return request.app.state.workspaces.list(archived)


@router.get("/workbench/archive", response_model=ArchiveDTO)
def archive(request: Request):
    """归档视图：已归档工作区，以及活跃工作区内已归档的会话。"""
    return ArchiveDTO(
        workspaces=request.app.state.workspaces.list(archived=True),
        conversations=request.app.state.store.list_conversations(archived=True),
    )


@router.post("/workbench/workspaces", response_model=WorkspaceDTO, status_code=201)
def create_workspace(body: WorkspaceCreate, request: Request):
    return request.app.state.workspaces.create(body.root_path, body.name)


@router.post(
    WORKSPACE_PICK_ROUTE,
    response_model=WorkspaceDTO,
    status_code=201,
    responses={204: {"description": "用户取消目录选择，不创建工作区"}},
)
def pick_workspace_directory(request: Request):
    """打开宿主目录选择器，确认后立即按目录名创建工作区；取消返回 204。"""
    require_local_request(request)
    try:
        path = choose_directory()
    except OSError as exc:
        logger.warning(
            "workspace directory picker failed",
            extra={"event": "workspace.directory_picker_failed", "context": {"error": type(exc).__name__}},
        )
        raise WorkbenchError(
            "workspace_picker_failed",
            "无法打开系统文件管理器，请检查桌面会话或手动使用工作区接口",
            409,
        ) from exc
    if path is None:
        return Response(status_code=204)
    return request.app.state.workspaces.create(str(path), None)


@router.post("/workbench/workspaces/{workspace_id}/reveal", status_code=204)
def reveal_workspace(workspace_id: str, request: Request):
    require_local_request(request)
    workspace = request.app.state.workspaces.get(workspace_id)
    path = Path(workspace.root_path)
    if not path.is_dir():
        raise WorkbenchError("workspace_path_missing", "工作区目录不存在", 404)
    try:
        reveal_directory(path)
    except OSError as exc:
        raise WorkbenchError("workspace_reveal_failed", "无法打开系统文件管理器", 409) from exc
    return Response(status_code=204)


@router.patch("/workbench/workspaces/{workspace_id}", response_model=WorkspaceDTO)
def update_workspace(workspace_id: str, body: WorkspaceUpdate, request: Request):
    return request.app.state.workspaces.update(workspace_id, body.name, body.a2ui_enabled)


@router.post("/workbench/workspaces/{workspace_id}/archive", response_model=WorkspaceDTO)
async def archive_workspace(workspace_id: str, request: Request):
    service = request.app.state.workspaces
    profile_ids = {profile.id for profile in service.profiles_for_workspace(workspace_id)}
    async with request.app.state.coordinator.locked_profiles(profile_ids):
        return service.archive(workspace_id)


@router.post("/workbench/workspaces/{workspace_id}/unarchive", response_model=WorkspaceDTO)
def unarchive_workspace(workspace_id: str, request: Request):
    return request.app.state.workspaces.unarchive(workspace_id)


@router.post("/workbench/workspaces/{workspace_id}/activate", response_model=WorkspaceDTO)
def activate_workspace(workspace_id: str, request: Request):
    return request.app.state.workspaces.activate(workspace_id)


@router.delete("/workbench/workspaces/{workspace_id}", status_code=204)
async def delete_workspace(workspace_id: str, request: Request):
    """永久删除必须经过归档；用户工作区目录始终保留。"""
    service = request.app.state.workspaces
    store = request.app.state.store
    coordinator = request.app.state.coordinator
    workspace = service.get(workspace_id)
    if workspace.archived_at is None:
        raise ConflictError("workspace_not_archived", "工作区必须先归档，才能永久删除")
    if workspace_id == service.current_id():
        raise ConflictError("workspace_active", "当前工作区不能永久删除")
    profiles = service.profiles_for_workspace(workspace_id)
    conversation_ids = service.conversation_ids_for_workspace(workspace_id)
    profile_ids = {profile.id for profile in profiles}

    async with coordinator.locked_profiles(profile_ids):
        # 1) 归档时已阻止活动 Run；这里仍做一次防御性检查。
        for conversation_id in conversation_ids:
            active = store.active_run_for_conversation(conversation_id)
            if active is not None:
                raise ConflictError("workspace_busy", "该工作区仍有未结算 Run，删除已中止")
        # 2) 工作区永久删除会移除整个 Agent Home，checkpoint 无需逐个加载 runtime；
        #    这也避免在 Provider 凭据缺失时把删除错误地依赖为模型可用。
        homes = service.delete_host(
            workspace_id,
            retain_agent_homes=False,
            reason="workspace_permanent_delete",
        )
        failed = service.delete_agent_homes(homes)
        for profile_id, home, detail in failed:
            profile = next((item for item in profiles if item.id == profile_id), None)
            if profile is not None:
                service.record_retention(workspace, profile, "agent_home_delete_failed", detail)
            logger.warning(
                "agent home deletion failed and was retained",
                extra={
                    "event": "workspace.agent_home_retain",
                    "context": {"workspace_id": workspace_id, "profile_id": profile_id, "path": str(home)},
                },
            )
    return Response(status_code=204)


@router.post("/workbench/conversations/{conversation_id}/archive", response_model=ConversationDTO)
async def archive_conversation(conversation_id: str, request: Request):
    store = request.app.state.store
    conversation = store.get_conversation(conversation_id)
    profile = effective_profile(store.get_profile(conversation.profile_id), conversation)
    async with request.app.state.coordinator.locked_profiles({profile.id}):
        archived = request.app.state.conversations.archive(conversation_id)
        return store.project_conversation(archived)


@router.post("/workbench/conversations/{conversation_id}/unarchive", response_model=ConversationDTO)
def unarchive_conversation(conversation_id: str, request: Request):
    archived = request.app.state.conversations.unarchive(conversation_id)
    return request.app.state.store.project_conversation(archived)


@router.patch("/workbench/conversations/{conversation_id}", response_model=ConversationDTO)
def update_conversation(conversation_id: str, body: ConversationUpdate, request: Request):
    conversation = request.app.state.conversations.rename(conversation_id, body.title)
    return request.app.state.store.project_conversation(conversation)


@router.get("/workbench/conversations/{conversation_id}/context-usage", response_model=ContextUsageDTO)
async def conversation_context_usage(conversation_id: str, request: Request):
    conversation = request.app.state.store.get_conversation(conversation_id)
    profile = effective_profile(request.app.state.store.get_profile(conversation.profile_id), conversation)
    try:
        usage = await request.app.state.coordinator.runtime.context_usage(profile, conversation_id)
    except Exception:
        usage = None
    if not usage:
        return ContextUsageDTO()
    return ContextUsageDTO(
        available=True,
        max_tokens=int(usage.get("max_tokens") or 0),
        used_tokens=int(usage.get("used_tokens") or 0),
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
        source=str(usage.get("source") or "empty"),
    )


@router.patch("/workbench/conversations/{conversation_id}/model", response_model=ConversationDTO)
async def update_conversation_model(conversation_id: str, body: ConversationModelUpdate, request: Request):
    if body.provider_id is None or body.model is None:
        raise WorkbenchError("model_selection_required", "必须同时选择 Provider 和模型", 422)
    store = request.app.state.store
    conversation = store.get_conversation(conversation_id)
    profile = effective_profile(store.get_profile(conversation.profile_id), conversation)
    async with request.app.state.coordinator.locked_profiles({profile.id}):
        request.app.state.providers.validate_binding(body.provider_id, body.model)
        level_set = "reasoning_level" in body.model_fields_set
        next_level = (
            body.reasoning_level
            if level_set
            else conversation.reasoning_level
            if conversation.provider_id == body.provider_id and conversation.model == body.model
            else None
        )
        request.app.state.providers.validate_reasoning_level(body.provider_id, body.model, next_level)
        conversation = request.app.state.conversations.update_model(
            conversation_id,
            body.provider_id,
            body.model,
            body.thinking,
            next_level,
            level_set,
        )
        return store.project_conversation(conversation)


@router.delete("/workbench/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, request: Request):
    service = request.app.state.conversations
    store = request.app.state.store
    coordinator = request.app.state.coordinator
    conversation = store.get_conversation(conversation_id)
    profile = effective_profile(store.get_profile(conversation.profile_id), conversation)
    async with coordinator.locked_profiles({profile.id}):
        service.ensure_deletable(conversation_id)
        await coordinator.runtime.delete_conversation(profile, conversation_id)
        service.delete(conversation_id)
    return Response(status_code=204)


@router.get("/workbench/providers/presets", response_model=list[ProviderPresetDTO])
def provider_presets(request: Request):
    return request.app.state.providers.presets()


@router.get("/workbench/secret-store/status", response_model=SecretStoreStatusDTO)
@router.get("/workbench/providers/secret-store", response_model=SecretStoreStatusDTO)
def secret_store_status(request: Request):
    return as_dto(SecretStoreStatusDTO, request.app.state.secret_store.status)


@router.get("/workbench/providers/export")
def export_providers(request: Request, format: Literal["json", "yaml"] = "json"):
    payload = request.app.state.providers.export_config()
    if format == "yaml":
        return Response(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            media_type="application/yaml",
        )
    return payload


@router.post("/workbench/providers/import", response_model=list[ProviderDTO], status_code=201)
def import_providers(body: dict, request: Request):
    service = request.app.state.providers
    records = service.import_config(body)
    return [provider_dto(service, record) for record in records]


@router.get("/workbench/providers", response_model=list[ProviderDTO])
def list_providers(request: Request):
    service = request.app.state.providers
    return [provider_dto(service, record) for record in service.list()]


@router.post("/workbench/providers", response_model=ProviderDTO, status_code=201)
async def create_provider(body: ProviderCreate, request: Request):
    service = request.app.state.providers
    provider_id = body.id or provider_slug(body.name)
    if body.id is None:
        existing = {item.id for item in service.list()}
        candidate = provider_id
        suffix = 2
        while candidate in existing:
            candidate = f"{provider_id}-{suffix}"
            suffix += 1
        provider_id = candidate
    record = ProviderRecord(
        id=provider_id,
        name=body.name.strip(),
        protocol=body.protocol,
        base_url=body.base_url,
        models_path=body.models_path,
        default_headers=body.default_headers,
        enabled=body.enabled,
        models=provider_models(body.models),
    )
    service.create(record, body.credential)
    return provider_dto(service, record)


@router.patch("/workbench/providers/{provider_id}", response_model=ProviderDTO)
async def update_provider(provider_id: str, body: ProviderUpdate, request: Request):
    service = request.app.state.providers
    store = request.app.state.store
    coordinator = request.app.state.coordinator
    profile_ids = store.profile_ids_for_provider(provider_id)
    async with coordinator.locked_profiles(profile_ids):
        if store.active_profile_ids(profile_ids):
            raise ConflictError("provider_busy", "Provider 仍被活动 Run 引用，不能变更")
        patch = body.model_dump(exclude_unset=True)
        if "models" in patch:
            patch["models"] = [item.to_dict() for item in provider_models(body.models or [])]
        record = service.update(provider_id, patch)
        if profile_ids:
            store.bump_runtime_revisions(profile_ids)
            await coordinator.runtime.invalidate_profiles(profile_ids)
    return provider_dto(service, record)


@router.delete("/workbench/providers/{provider_id}", status_code=204)
async def delete_provider(provider_id: str, request: Request):
    store = request.app.state.store
    references = store.provider_reference_ids(provider_id)
    if references:
        raise WorkbenchError("provider_in_use", "Provider 仍被专家、会话或历史 Run 使用，不能删除")
    request.app.state.providers.delete(provider_id)
    return Response(status_code=204)


@router.put("/workbench/providers/{provider_id}/credential", response_model=CredentialStatus)
async def set_provider_credential(provider_id: str, body: CredentialUpdate, request: Request):
    service = request.app.state.providers
    store = request.app.state.store
    coordinator = request.app.state.coordinator
    service.get(provider_id)
    profile_ids = store.profile_ids_for_provider(provider_id)
    async with coordinator.locked_profiles(profile_ids):
        if store.active_profile_ids(profile_ids):
            raise ConflictError("provider_busy", "Provider 仍被活动 Run 引用，不能变更凭据")
        service.set_credential(provider_id, body.secret)
        if profile_ids:
            store.bump_runtime_revisions(profile_ids)
            await coordinator.runtime.invalidate_profiles(profile_ids)
    return CredentialStatus(secret_configured=True)


@router.delete("/workbench/providers/{provider_id}/credential", response_model=CredentialStatus)
async def delete_provider_credential(provider_id: str, request: Request):
    service = request.app.state.providers
    store = request.app.state.store
    coordinator = request.app.state.coordinator
    service.get(provider_id)
    profile_ids = store.profile_ids_for_provider(provider_id)
    async with coordinator.locked_profiles(profile_ids):
        if store.active_profile_ids(profile_ids):
            raise ConflictError("provider_busy", "Provider 仍被活动 Run 引用，不能变更凭据")
        service.delete_credential(provider_id)
        if profile_ids:
            store.bump_runtime_revisions(profile_ids)
            await coordinator.runtime.invalidate_profiles(profile_ids)
    return CredentialStatus(secret_configured=False)


@router.post("/workbench/providers/discover-models", response_model=DiscoverModelsResponse)
async def discover_models(body: DiscoverModelsRequest, request: Request):
    models, warning = await request.app.state.providers.discover(
        provider_id=body.provider_id,
        protocol=body.protocol,
        base_url=body.base_url,
        models_path=body.models_path,
        default_headers=body.default_headers,
        api_key=body.api_key,
    )
    return DiscoverModelsResponse(
        models=[ProviderModelDTO.model_validate(item) for item in models],
        warning=warning,
    )


@router.post("/workbench/conversations", response_model=ConversationDTO)
def create_conversation(body: ConversationCreate, request: Request):
    return request.app.state.store.create_conversation(body.workspace_id, body.title)


@router.get("/workbench/conversations/{conversation_id}/snapshot", response_model=ConversationSnapshot)
def snapshot(conversation_id: str, request: Request):
    return snapshot_response(request, conversation_id)


@router.post("/workbench/conversations/{conversation_id}/runs", response_model=RunCreateResult, status_code=202)
async def create_run(conversation_id: str, body: RunCreate, request: Request):
    run, replay = await request.app.state.coordinator.admit_run(conversation_id, body.operation_id, body.message)
    if not replay:
        request.app.state.coordinator.start_run(run.id, body.message)
    return {"run": run, "idempotent_replay": replay}


@router.get("/workbench/runs/{run_id}", response_model=RunDTO)
def get_run(run_id: str, request: Request):
    return request.app.state.store.get_run(run_id)


@router.get("/workbench/runs/{run_id}/events")
async def events(run_id: str, request: Request, after: int = Query(default=0, ge=0)):
    async def stream():
        async for event in request.app.state.coordinator.events(run_id, after):
            if await request.is_disconnected():
                break
            if event["type"] == "heartbeat":
                yield ": heartbeat\n\n"
                continue
            data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            yield f"id: {event['run_id']}:{event['seq']}\nevent: {event['type']}\ndata: {data}\nretry: 1500\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/workbench/runs/{run_id}/cancel", response_model=RunDTO)
async def cancel(run_id: str, request: Request):
    await request.app.state.coordinator.cancel(run_id)
    return request.app.state.store.get_run(run_id)


@router.post("/workbench/runs/{run_id}/approval", response_model=RunDTO)
async def approval(run_id: str, body: ApprovalRequest, request: Request):
    await request.app.state.coordinator.approve(
        run_id,
        body.decision,
        answer=body.answer,
        expected_action_hash=body.expected_action_hash,
        expected_interrupt_id=body.interrupt_id,
    )
    return request.app.state.store.get_run(run_id)


@router.post("/workbench/conversations/{conversation_id}/actions", response_model=RunCreateResult, status_code=202)
async def action(conversation_id: str, body: ActionRequest, request: Request):
    message = "请处理这个 A2UI action：" + json.dumps(body.action, ensure_ascii=False)
    run, replay = await request.app.state.coordinator.admit_run(conversation_id, body.operation_id, message)
    if not replay:
        request.app.state.coordinator.start_run(run.id, message)
    return {"run": run, "idempotent_replay": replay}


@router.get("/workbench/artifacts/{artifact_id}")
def artifact(artifact_id: str, request: Request):
    store = request.app.state.store
    with store.sessions() as session:
        item = session.get(ArtifactRecord, artifact_id)
        if item is None:
            raise WorkbenchError("artifact_not_found", "Artifact 不存在", 404)
        candidate = resolve_artifact_path(store, item)
        return FileResponse(candidate, media_type=item.content_type, filename=item.name)
