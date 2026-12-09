from __future__ import annotations

from dataclasses import asdict
from typing import Literal

import yaml
from fastapi import APIRouter, Request, Response

from api.dependencies import services
from application.views import ProviderDraft, ProviderModelInput
from schemas import (
    CredentialStatus,
    CredentialUpdate,
    DiscoverModelsRequest,
    DiscoverModelsResponse,
    ProviderCreate,
    ProviderDTO,
    ProviderModelDTO,
    ProviderPresetDTO,
    ProviderUpdate,
    SecretStoreStatusDTO,
)

router = APIRouter()


def _models(values: list[ProviderModelDTO]) -> list[ProviderModelInput]:
    return [ProviderModelInput(**item.model_dump(mode="json")) for item in values]


@router.get("/workbench/providers/presets", response_model=list[ProviderPresetDTO])
def provider_presets(request: Request):
    return services(request).providers.presets()


@router.get("/workbench/secret-store/status", response_model=SecretStoreStatusDTO)
@router.get("/workbench/providers/secret-store", response_model=SecretStoreStatusDTO)
def secret_store_status(request: Request):
    return services(request).providers.secret_status()


@router.get("/workbench/providers/export")
def export_providers(request: Request, format: Literal["json", "yaml"] = "json"):
    payload = services(request).providers.export_config().payload
    if format == "yaml":
        return Response(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            media_type="application/yaml",
        )
    return payload


@router.post("/workbench/providers/import", response_model=list[ProviderDTO], status_code=201)
def import_providers(body: dict, request: Request):
    return services(request).provider_commands.import_config(body)


@router.get("/workbench/providers", response_model=list[ProviderDTO])
def list_providers(request: Request):
    return services(request).providers.list()


@router.post("/workbench/providers", response_model=ProviderDTO, status_code=201)
async def create_provider(body: ProviderCreate, request: Request):
    draft = ProviderDraft(
        id=body.id,
        name=body.name,
        protocol=body.protocol,
        base_url=body.base_url,
        models_path=body.models_path,
        default_headers=body.default_headers,
        enabled=body.enabled,
        models=_models(body.models),
        credential=body.credential,
    )
    return await services(request).provider_commands.create(draft)


@router.patch("/workbench/providers/{provider_id}", response_model=ProviderDTO)
async def update_provider(provider_id: str, body: ProviderUpdate, request: Request):
    fields = body.model_fields_set
    patch = body.model_dump(exclude_unset=True, mode="json")
    models_set = "models" in fields
    models = _models(body.models or []) if models_set else None
    patch.pop("models", None)
    return await services(request).provider_commands.update(provider_id, patch, models, models_set)


@router.delete("/workbench/providers/{provider_id}", status_code=204)
async def delete_provider(provider_id: str, request: Request):
    await services(request).provider_commands.delete(provider_id)
    return Response(status_code=204)


@router.put("/workbench/providers/{provider_id}/credential", response_model=CredentialStatus)
async def set_provider_credential(provider_id: str, body: CredentialUpdate, request: Request):
    await services(request).provider_commands.set_credential(provider_id, body.secret)
    return CredentialStatus(secret_configured=True)


@router.delete("/workbench/providers/{provider_id}/credential", response_model=CredentialStatus)
async def delete_provider_credential(provider_id: str, request: Request):
    await services(request).provider_commands.delete_credential(provider_id)
    return CredentialStatus(secret_configured=False)


@router.post("/workbench/providers/discover-models", response_model=DiscoverModelsResponse)
async def discover_models(body: DiscoverModelsRequest, request: Request):
    result = await services(request).provider_commands.discover(
        provider_id=body.provider_id,
        protocol=body.protocol,
        base_url=body.base_url,
        models_path=body.models_path,
        default_headers=body.default_headers,
        api_key=body.api_key,
    )
    return DiscoverModelsResponse(
        models=[ProviderModelDTO(**asdict(item)) for item in result.models],
        warning=result.warning,
    )
