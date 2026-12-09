from __future__ import annotations

from fastapi import APIRouter, Request

from api.dependencies import services
from schemas import ProfileDTO, ProfileUpdate

router = APIRouter()


@router.get("/workbench/profiles", response_model=list[ProfileDTO])
def profiles(request: Request):
    return services(request).profiles.list()


@router.patch("/workbench/profiles/{profile_id}", response_model=ProfileDTO)
async def update_profile(profile_id: str, body: ProfileUpdate, request: Request):
    fields = body.model_fields_set
    return await services(request).profile_commands.update(
        profile_id,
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
