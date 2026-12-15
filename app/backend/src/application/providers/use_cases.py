from __future__ import annotations

import re

from application.ports import RuntimeLocks
from application.providers.ports import ProviderCatalog, ProviderReferences, ProviderRuntime, ProviderWriter
from application.sqlite_write_worker import SQLiteWriteWorker, continue_after_settled_write, run_sqlite_write
from application.views import (
    ProviderDiscoveryResult,
    ProviderDraft,
    ProviderExportView,
    ProviderModelInput,
    ProviderPresetView,
    ProviderView,
    SecretStoreStatusView,
)
from errors import ConflictError


def provider_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", value.strip().lower()).strip(".-_")
    return slug[:64] or "provider"


class ProviderQueries:
    """Provider 列表、预设、导出与密钥状态读取。"""

    def __init__(self, catalog: ProviderCatalog):
        self.catalog = catalog

    def presets(self) -> list[ProviderPresetView]:
        return self.catalog.presets()

    def list(self) -> list[ProviderView]:
        return self.catalog.list()

    def export_config(self) -> ProviderExportView:
        return self.catalog.export_config()

    def secret_status(self) -> SecretStoreStatusView:
        return self.catalog.secret_status()


class ProviderCommands:
    """Provider 配置、凭据、发现与导入。"""

    def __init__(
        self,
        catalog: ProviderCatalog,
        writer: ProviderWriter,
        references: ProviderReferences,
        runtime: ProviderRuntime,
        locks: RuntimeLocks,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        self.catalog = catalog
        self.writer = writer
        self.references = references
        self.runtime = runtime
        self.locks = locks
        self.write_worker = write_worker

    def import_config(self, payload: dict) -> list[ProviderView]:
        return self.catalog.import_config(payload)

    async def create(self, draft: ProviderDraft) -> ProviderView:
        provider_id = draft.id
        if provider_id is None:
            base = provider_slug(draft.name)
            existing = {item.id for item in self.catalog.list()}
            candidate = base
            suffix = 2
            while candidate in existing:
                candidate = f"{base}-{suffix}"
                suffix += 1
            provider_id = candidate
        return await run_sqlite_write(
            self.write_worker,
            lambda: self.writer.create(
                ProviderDraft(
                    id=provider_id,
                    name=draft.name.strip(),
                    protocol=draft.protocol,
                    base_url=draft.base_url,
                    models_path=draft.models_path,
                    default_headers=draft.default_headers,
                    enabled=draft.enabled,
                    models=draft.models,
                    credential=draft.credential,
                )
            ),
        )

    async def update(
        self,
        provider_id: str,
        patch: dict,
        models: list[ProviderModelInput] | None,
        models_set: bool,
    ) -> ProviderView:
        runtime_ids = self.references.runtime_ids_for_provider(provider_id)
        async with self.locks.locked_runtimes(runtime_ids):
            if self.references.active_runtime_ids(runtime_ids):
                raise ConflictError("provider_busy", "Provider 仍被活动 Run 引用，不能变更")

            async def finish_update(_record: ProviderView) -> None:
                if runtime_ids:
                    await run_sqlite_write(
                        self.write_worker, lambda: self.references.bump_runtime_revisions(runtime_ids)
                    )
                    await self.runtime.invalidate_runtimes(runtime_ids)

            return await continue_after_settled_write(
                run_sqlite_write(
                    self.write_worker,
                    lambda: self.writer.update(provider_id, patch, models if models_set else None),
                ),
                finish_update,
            )

    async def delete(self, provider_id: str) -> None:
        async def invalidate_after_delete(runtime_ids: set[str]) -> None:
            if runtime_ids:
                await self.runtime.invalidate_runtimes(runtime_ids)

        await continue_after_settled_write(
            run_sqlite_write(self.write_worker, lambda: self.writer.delete(provider_id)),
            invalidate_after_delete,
        )

    async def set_credential(self, provider_id: str, secret: str) -> None:
        await self._change_credential(provider_id, lambda: self.writer.set_credential(provider_id, secret))

    async def delete_credential(self, provider_id: str) -> None:
        await self._change_credential(provider_id, lambda: self.writer.delete_credential(provider_id))

    async def _change_credential(self, provider_id: str, action) -> None:
        self.catalog.get(provider_id)
        runtime_ids = self.references.runtime_ids_for_provider(provider_id)
        async with self.locks.locked_runtimes(runtime_ids):
            if self.references.active_runtime_ids(runtime_ids):
                raise ConflictError("provider_busy", "Provider 仍被活动 Run 引用，不能变更")

            async def finish_change(_result: None) -> None:
                if runtime_ids:
                    await run_sqlite_write(
                        self.write_worker, lambda: self.references.bump_runtime_revisions(runtime_ids)
                    )
                    await self.runtime.invalidate_runtimes(runtime_ids)

            await continue_after_settled_write(run_sqlite_write(self.write_worker, action), finish_change)

    async def discover(
        self,
        *,
        provider_id: str | None,
        protocol: str,
        base_url: str,
        models_path: str | None,
        default_headers: dict[str, str],
        api_key: str | None,
    ) -> ProviderDiscoveryResult:
        return await self.writer.discover(
            provider_id=provider_id,
            protocol=protocol,
            base_url=base_url,
            models_path=models_path,
            default_headers=default_headers,
            api_key=api_key,
        )
