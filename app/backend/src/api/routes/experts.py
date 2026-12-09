from __future__ import annotations

from fastapi import APIRouter, Request

from api.dependencies import services
from schemas import ExpertDTO, ExpertUpdate

router = APIRouter()


@router.get("/workbench/experts", response_model=list[ExpertDTO])
def experts(request: Request):
    return services(request).experts.list()


@router.get("/workbench/experts/{expert_id}", response_model=ExpertDTO)
def expert(expert_id: str, request: Request):
    return services(request).experts.get(expert_id)


@router.patch("/workbench/experts/{expert_id}", response_model=ExpertDTO)
async def update_expert(expert_id: str, body: ExpertUpdate, request: Request):
    fields = body.model_fields_set
    return await services(request).expert_commands.update(
        expert_id,
        name=body.name,
        prompt=body.prompt,
        provider_id=body.provider_id,
        provider_set="provider_id" in fields,
        model=body.model,
        thinking=body.thinking,
        thinking_set="thinking" in fields,
        reasoning_level=body.reasoning_level,
        reasoning_level_set="reasoning_level" in fields,
    )
