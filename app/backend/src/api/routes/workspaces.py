from __future__ import annotations

from fastapi import APIRouter, Request, Response

from api.constants import WORKSPACE_PICK_ROUTE
from api.dependencies import services
from api.security import require_local_request
from schemas import (
    ArchiveDTO,
    WorkspaceCreate,
    WorkspaceDTO,
    WorkspaceRuntimeConfigDTO,
    WorkspaceRuntimeConfigUpdate,
    WorkspaceUpdate,
)

router = APIRouter()


@router.get("/workbench/workspaces", response_model=list[WorkspaceDTO])
def workspaces(request: Request, archived: bool = False):
    return services(request).workspaces.list(archived)


@router.get("/workbench/archive", response_model=ArchiveDTO)
def archive(request: Request):
    """归档视图：已归档工作区，以及活跃工作区内已归档的会话。"""
    return services(request).archives.load()


@router.post("/workbench/workspaces", response_model=WorkspaceDTO, status_code=201)
def create_workspace(body: WorkspaceCreate, request: Request):
    return services(request).workspace_commands.create(body.root_path, body.name)


@router.post(
    WORKSPACE_PICK_ROUTE,
    response_model=WorkspaceDTO,
    status_code=201,
    responses={204: {"description": "用户取消目录选择，不创建工作区"}},
)
def pick_workspace_directory(request: Request):
    """打开宿主目录选择器，确认后立即按目录名创建工作区；取消返回 204。"""
    require_local_request(request)
    workspace = services(request).workspace_commands.pick_directory()
    if workspace is None:
        return Response(status_code=204)
    return workspace


@router.post("/workbench/workspaces/{workspace_id}/reveal", status_code=204)
def reveal_workspace(workspace_id: str, request: Request):
    require_local_request(request)
    services(request).workspace_commands.reveal(workspace_id)
    return Response(status_code=204)


@router.patch("/workbench/workspaces/{workspace_id}", response_model=WorkspaceDTO)
def update_workspace(workspace_id: str, body: WorkspaceUpdate, request: Request):
    return services(request).workspace_commands.update(workspace_id, body.name, body.a2ui_enabled)


@router.get(
    "/workbench/workspaces/{workspace_id}/runtime-config",
    response_model=WorkspaceRuntimeConfigDTO,
)
def workspace_runtime_config(workspace_id: str, request: Request):
    return services(request).workspaces.runtime_config(workspace_id)


@router.patch(
    "/workbench/workspaces/{workspace_id}/runtime-config",
    response_model=WorkspaceRuntimeConfigDTO,
)
async def update_workspace_runtime_config(
    workspace_id: str,
    body: WorkspaceRuntimeConfigUpdate,
    request: Request,
):
    fields = body.model_fields_set
    return await services(request).workspace_commands.update_runtime_config(
        workspace_id,
        prompt=body.prompt,
        provider_id=body.provider_id,
        provider_set="provider_id" in fields,
        model=body.model,
        thinking=body.thinking,
        thinking_set="thinking" in fields,
        reasoning_level=body.reasoning_level,
        reasoning_level_set="reasoning_level" in fields,
        expected_revision=body.expected_revision,
    )


@router.post("/workbench/workspaces/{workspace_id}/archive", response_model=WorkspaceDTO)
async def archive_workspace(workspace_id: str, request: Request):
    return await services(request).workspace_commands.archive(workspace_id)


@router.post("/workbench/workspaces/{workspace_id}/unarchive", response_model=WorkspaceDTO)
def unarchive_workspace(workspace_id: str, request: Request):
    return services(request).workspace_commands.unarchive(workspace_id)


@router.post("/workbench/workspaces/{workspace_id}/activate", response_model=WorkspaceDTO)
def activate_workspace(workspace_id: str, request: Request):
    return services(request).workspace_commands.activate(workspace_id)


@router.delete("/workbench/workspaces/{workspace_id}", status_code=204)
async def delete_workspace(workspace_id: str, request: Request):
    """永久删除必须经过归档；用户工作区目录始终保留。"""
    await services(request).workspace_commands.delete(workspace_id)
    return Response(status_code=204)
