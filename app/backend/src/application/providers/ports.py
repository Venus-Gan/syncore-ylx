from __future__ import annotations

from typing import Protocol

from application.views import (
    ProviderDiscoveryResult,
    ProviderDraft,
    ProviderExportView,
    ProviderModelInput,
    ProviderPresetView,
    ProviderView,
    SecretStoreStatusView,
)


class ProviderCatalog(Protocol):
    def presets(self) -> list[ProviderPresetView]: ...

    def list(self) -> list[ProviderView]: ...

    def get(self, provider_id: str) -> ProviderView: ...

    def export_config(self) -> ProviderExportView: ...

    def import_config(self, payload: dict) -> list[ProviderView]: ...

    def secret_status(self) -> SecretStoreStatusView: ...


class ProviderWriter(Protocol):
    def create(self, draft: ProviderDraft) -> ProviderView: ...

    def update(
        self,
        provider_id: str,
        patch: dict,
        models: list[ProviderModelInput] | None = None,
    ) -> ProviderView: ...

    def delete(self, provider_id: str) -> set[str]: ...

    def set_credential(self, provider_id: str, secret: str) -> None: ...

    def delete_credential(self, provider_id: str) -> None: ...

    async def discover(
        self,
        *,
        provider_id: str | None,
        protocol: str,
        base_url: str,
        models_path: str | None,
        default_headers: dict[str, str],
        api_key: str | None,
    ) -> ProviderDiscoveryResult: ...


class ProviderReferences(Protocol):
    def runtime_ids_for_provider(self, provider_id: str) -> set[str]: ...

    def active_runtime_ids(self, runtime_ids: set[str] | None = None) -> set[str]: ...

    def bump_runtime_revisions(self, runtime_ids: set[str]) -> None: ...


class ProviderBindings(Protocol):
    """Conversation/Expert/Workspace 共用的 Provider 绑定校验 seam。"""

    def validate_binding(self, provider_id: str | None, model_id: str | None) -> None: ...

    def validate_reasoning_level(self, provider_id: str, model_id: str, level: str | None) -> None: ...


class ProviderRuntime(Protocol):
    async def invalidate_runtimes(self, runtime_ids: set[str]) -> None: ...
