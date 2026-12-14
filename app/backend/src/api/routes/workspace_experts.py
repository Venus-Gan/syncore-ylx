from __future__ import annotations

from fastapi import APIRouter, Request, Response

from api.dependencies import services
from schemas import (
    WorkspaceExpertCreate,
    WorkspaceExpertDTO,
    WorkspaceExpertUpdate,
)

router = APIRouter()


@router.get("/workbench/workspace-experts", response_model=list[WorkspaceExpertDTO])
def workspace_experts(workspace_id: str, request: Request, archived: bool = False):
    return services(request).workspace_experts.list(workspace_id, archived)


@router.post(
    "/workbench/workspace-experts",
    response_model=WorkspaceExpertDTO,
    status_code=201,
)
async def create_workspace_expert(body: WorkspaceExpertCreate, request: Request):
    return await services(request).workspace_expert_commands.create(
        workspace_id=body.workspace_id,
        expert_id=body.expert_id,
        config_overrides=body.config_overrides.model_dump(exclude_unset=True),
    )


@router.get(
    "/workbench/workspace-experts/{workspace_expert_id}",
    response_model=WorkspaceExpertDTO,
)
def workspace_expert(workspace_expert_id: str, request: Request):
    return services(request).workspace_experts.get(workspace_expert_id)


@router.patch(
    "/workbench/workspace-experts/{workspace_expert_id}",
    response_model=WorkspaceExpertDTO,
)
async def update_workspace_expert(
    workspace_expert_id: str,
    body: WorkspaceExpertUpdate,
    request: Request,
):
    return await services(request).workspace_expert_commands.update_config(
        workspace_expert_id,
        body.config_overrides.model_dump(exclude_unset=True),
    )


@router.post(
    "/workbench/workspace-experts/{workspace_expert_id}/sync",
    response_model=WorkspaceExpertDTO,
)
async def sync_workspace_expert(workspace_expert_id: str, request: Request):
    return await services(request).workspace_expert_commands.sync(workspace_expert_id)


@router.post(
    "/workbench/workspace-experts/{workspace_expert_id}/archive",
    response_model=WorkspaceExpertDTO,
)
async def archive_workspace_expert(workspace_expert_id: str, request: Request):
    return await services(request).workspace_expert_commands.archive(workspace_expert_id)


@router.delete("/workbench/workspace-experts/{workspace_expert_id}", status_code=204)
async def delete_workspace_expert(workspace_expert_id: str, request: Request):
    await services(request).workspace_expert_commands.delete(workspace_expert_id)
    return Response(status_code=204)
