from __future__ import annotations

from fastapi import APIRouter, Request, Response

from api.dependencies import services
from schemas import ConversationDTO, ExpertConversationCreate, ExpertCreate, ExpertDTO, ExpertUpdate

router = APIRouter()


@router.get("/workbench/experts", response_model=list[ExpertDTO])
def experts(request: Request):
    return services(request).experts.list()


@router.post("/workbench/experts", response_model=ExpertDTO, status_code=201)
def create_expert(body: ExpertCreate, request: Request):
    return services(request).expert_commands.create(
        name=body.name,
        description=body.description,
        prompt=body.prompt,
        provider_id=body.provider_id,
        model=body.model,
        thinking=body.thinking,
        reasoning_level=body.reasoning_level,
        source_workspace_id=body.source_workspace_id,
    )


@router.get("/workbench/experts/{expert_id}", response_model=ExpertDTO)
def expert(expert_id: str, request: Request):
    return services(request).experts.get(expert_id)


@router.patch("/workbench/experts/{expert_id}", response_model=ExpertDTO)
async def update_expert(expert_id: str, body: ExpertUpdate, request: Request):
    fields = body.model_fields_set
    return await services(request).expert_commands.update(
        expert_id,
        name=body.name,
        description=body.description,
        description_set="description" in fields,
        prompt=body.prompt,
        provider_id=body.provider_id,
        provider_set="provider_id" in fields,
        model=body.model,
        thinking=body.thinking,
        thinking_set="thinking" in fields,
        reasoning_level=body.reasoning_level,
        reasoning_level_set="reasoning_level" in fields,
    )


@router.post("/workbench/experts/{expert_id}/archive", response_model=ExpertDTO)
async def archive_expert(expert_id: str, request: Request):
    return await services(request).expert_commands.archive(expert_id)


@router.post("/workbench/experts/{expert_id}/unarchive", response_model=ExpertDTO)
async def unarchive_expert(expert_id: str, request: Request):
    return await services(request).expert_commands.unarchive(expert_id)


@router.delete("/workbench/experts/{expert_id}", status_code=204)
async def delete_expert(expert_id: str, request: Request, confirm: bool = False):
    """永久删除必须已归档、显式确认且无活动 Run/WorkspaceExpert 引用。"""
    await services(request).expert_commands.delete(expert_id, confirm=confirm)
    return Response(status_code=204)


@router.post("/workbench/experts/{expert_id}/conversations", response_model=ConversationDTO)
async def create_expert_conversation(expert_id: str, body: ExpertConversationCreate, request: Request):
    return await services(request).conversation_commands.create(
        None,
        body.title,
        expert_owner_id=expert_id,
    )
