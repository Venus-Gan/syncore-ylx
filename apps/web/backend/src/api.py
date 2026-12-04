from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import TypeAdapter

from schemas import (
    ActionRequest,
    ApprovalRequest,
    BootstrapResponse,
    ConversationCreate,
    ConversationDTO,
    ConversationSnapshot,
    ProfileDTO,
    ProfileUpdate,
    RunCreate,
    RunCreateResult,
    RunDTO,
    WorkspaceDTO,
)
from store import WorkbenchError

router = APIRouter()


def as_dto(model, value):
    return TypeAdapter(model).validate_python(value)


def snapshot_response(request: Request, conversation_id: str) -> ConversationSnapshot:
    raw = request.app.state.store.snapshot(conversation_id)
    raw = request.app.state.coordinator.apply_snapshot(raw)
    return as_dto(ConversationSnapshot, raw)


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/workbench/bootstrap", response_model=BootstrapResponse)
def bootstrap(request: Request):
    store = request.app.state.store
    workspaces = store.list_workspaces()
    current_workspace_id = store.current_workspace_id()
    profiles = store.list_profiles()
    conversations = store.list_conversations()
    current_conversation = next(
        (item for item in conversations if item.workspace_id == current_workspace_id),
        conversations[0],
    )
    snapshot = snapshot_response(request, current_conversation.id)
    return {
        "workspaces": workspaces,
        "current_workspace_id": current_workspace_id,
        "profiles": profiles,
        "conversations": conversations,
        "snapshot": snapshot,
        "runtime": request.app.state.settings.runtime,
        "model": request.app.state.settings.openai_model,
    }


@router.get("/workbench/profiles", response_model=list[ProfileDTO])
def profiles(request: Request):
    return request.app.state.store.list_profiles()


@router.patch("/workbench/profiles/{profile_id}", response_model=ProfileDTO)
async def update_profile(profile_id: str, body: ProfileUpdate, request: Request):
    profile = request.app.state.store.update_profile(profile_id, body.name, body.prompt)
    await request.app.state.coordinator.runtime.reconfigure(profile)
    return profile


@router.get("/workbench/conversations", response_model=list[ConversationDTO])
def conversations(request: Request, profile_id: str | None = None):
    return request.app.state.store.list_conversations(profile_id)


@router.get("/workbench/workspaces", response_model=list[WorkspaceDTO])
def workspaces(request: Request):
    return request.app.state.store.list_workspaces()


@router.post("/workbench/conversations", response_model=ConversationDTO)
def create_conversation(body: ConversationCreate, request: Request):
    return request.app.state.store.create_conversation(body.workspace_id, body.title)


@router.get("/workbench/conversations/{conversation_id}/snapshot", response_model=ConversationSnapshot)
def snapshot(conversation_id: str, request: Request):
    return snapshot_response(request, conversation_id)


@router.post("/workbench/conversations/{conversation_id}/runs", response_model=RunCreateResult, status_code=202)
async def create_run(conversation_id: str, body: RunCreate, request: Request):
    run, replay = request.app.state.store.create_run(conversation_id, body.operation_id, body.message)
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
            data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            yield f"event: {event['type']}\ndata: {data}\nretry: 1500\n\n"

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
    await request.app.state.coordinator.approve(run_id, body.decision)
    return request.app.state.store.get_run(run_id)


@router.post("/workbench/conversations/{conversation_id}/actions", response_model=RunCreateResult, status_code=202)
async def action(conversation_id: str, body: ActionRequest, request: Request):
    message = "请处理这个 A2UI action：" + json.dumps(body.action, ensure_ascii=False)
    run, replay = request.app.state.store.create_run(conversation_id, body.operation_id, message)
    if not replay:
        request.app.state.coordinator.start_run(run.id, message)
    return {"run": run, "idempotent_replay": replay}


@router.get("/workbench/artifacts/{artifact_id}")
def artifact(artifact_id: str, request: Request):
    with request.app.state.store.sessions() as session:
        from db_models import ArtifactRecord

        item = session.get(ArtifactRecord, artifact_id)
        if item is None:
            raise WorkbenchError("artifact_not_found", "Artifact 不存在", 404)
        profile = request.app.state.store.get_profile(item.profile_id)
        root = Path(profile.agent_home).resolve()
        candidate = (root / item.relative_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise WorkbenchError("artifact_forbidden", "Artifact 路径越界", 403) from exc
        if ".octop" in candidate.parts or ".env" in candidate.name or not candidate.is_file():
            raise WorkbenchError("artifact_forbidden", "Artifact 不可读取", 403)
        return FileResponse(candidate, media_type=item.content_type, filename=item.name)
