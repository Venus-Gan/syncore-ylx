from __future__ import annotations

import asyncio
from contextlib import aclosing
from pathlib import Path
from typing import Any

from a2ui_projector import A2UIStreamProjector
from application.runs.ports import RuntimeAdapter
from config import Settings
from domain.policy import security_snapshot
from providers import ProviderService
from runtime.octop.agent_factory import AgentFactory, _RuntimeEntry
from runtime.octop.checkpoints import CheckpointStore
from runtime.octop.provider_assembly import ProviderModelAssembly
from runtime.octop.stream import StreamProjector
from runtime_events import project_attempt_id
from runtime_fake import FakeRuntime
from runtime_request import RuntimeRequest


class OctopRuntime:
    """Octop RuntimeAdapter 兼容 facade；装配与投影位于内部模块。"""

    def __init__(self, settings: Settings, providers: ProviderService, observability):
        self.settings = settings
        self.observability = observability
        self.projector = A2UIStreamProjector()
        self._assembly = ProviderModelAssembly(settings, providers)
        self._agents = AgentFactory(observability)
        self._streams = StreamProjector(self.projector, observability)
        self._checkpoints = CheckpointStore()

    @property
    def providers(self):
        return self._assembly.providers

    @providers.setter
    def providers(self, value) -> None:
        self._assembly.providers = value

    @property
    def entries(self) -> dict[str, _RuntimeEntry]:
        return self._agents.entries

    @property
    def _manager(self):
        return self._agents.manager

    @_manager.setter
    def _manager(self, value) -> None:
        self._agents.manager = value

    @property
    def _locks(self):
        return self._agents.locks

    def _manager_instance(self):
        return self._agents.manager_instance()

    def _lock(self, profile_id: str):
        return self._agents.lock(profile_id)

    @staticmethod
    def _protocol(protocol: str) -> tuple[str, str]:
        return ProviderModelAssembly.protocol(protocol)

    def _provider_configs(self, profile) -> tuple[list[Any], dict[str, str], str | None, str]:
        return self._assembly.provider_configs(profile)

    def _provider_spec(self, profile):
        return self._assembly.provider_spec(profile)

    def _model_config(self, meta, protocol: str, thinking: bool | None):
        return self._assembly.model_config(meta, protocol, thinking)

    def _resolve_reasoning_level(self, profile) -> str | None:
        return self._assembly.resolve_reasoning_level(profile)

    def _build_request(self, profile) -> tuple[RuntimeRequest, list[Any], dict[str, str]]:
        return self._assembly.build_request(profile, a2ui_prompt_snippet=self.projector.prompt_snippet)

    def _agent_config(self, request: RuntimeRequest, providers: list[Any]):
        return self._agents.agent_config(request, providers)

    async def _ensure_agent(
        self,
        request: RuntimeRequest,
        providers: list[Any],
        fingerprints: dict[str, str],
    ) -> _RuntimeEntry:
        return await self._agents.ensure_agent(request, providers, fingerprints)

    async def prepare_request(self, profile) -> RuntimeRequest:
        request, providers, fingerprints = self._build_request(profile)
        async with self._lock(request.runtime_id):
            await self._ensure_agent(request, providers, fingerprints)
        return request

    def request_from_run(self, run, profile) -> RuntimeRequest:
        system_prompt = profile.prompt
        if bool(run.a2ui_enabled):
            system_prompt += "\n" + self.projector.prompt_snippet
        return RuntimeRequest.from_run(run, profile, system_prompt)

    async def stream(self, profile, conversation_id, run_id, message, resume_decision):
        if isinstance(profile, RuntimeRequest):
            request = profile
            providers, fingerprints, _provider_id, _model = self._provider_configs(request)
        else:
            request, providers, fingerprints = self._build_request(profile)
        async with self._lock(request.runtime_id):
            entry = await self._ensure_agent(request, providers, fingerprints)
        async with aclosing(
            self._stream_request(
                request,
                providers,
                entry,
                conversation_id,
                run_id,
                message,
                resume_decision,
            )
        ) as events:
            async for event in events:
                yield project_attempt_id(event, request.event_attempt_id)

    async def _stream_request(
        self,
        request: RuntimeRequest,
        providers: list[Any],
        entry: _RuntimeEntry,
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: str | None,
    ):
        manager = self._manager_instance()
        async with aclosing(
            self._streams.project(
                manager=manager,
                entry=entry,
                request=request,
                providers=providers,
                conversation_id=conversation_id,
                run_id=run_id,
                message=message,
                resume_decision=resume_decision,
            )
        ) as events:
            async for event in events:
                yield event

    def security_snapshot(self) -> dict:
        return security_snapshot()

    def cancel(self, profile, conversation_id: str) -> None:
        runtime_id = profile.runtime_id if isinstance(profile, RuntimeRequest) else str(profile.id)
        entry = self.entries.get(runtime_id)
        if entry is not None:
            self._agents.cancel(entry, conversation_id)

    async def context_usage(self, profile, conversation_id: str) -> dict | None:
        request = await self.prepare_request(profile)
        entry = self.entries.get(request.runtime_id)
        if entry is None:
            return None
        return await self._agents.context_usage(entry, conversation_id)

    @staticmethod
    def _delete_persisted_checkpoint_thread(agent_home: str | Path, conversation_id: str) -> None:
        CheckpointStore.delete_persisted_thread(agent_home, conversation_id)

    async def delete_conversation(self, profile, conversation_id: str) -> None:
        """调用 Octop 公共 checkpoint 删除契约；运行时未加载时清理磁盘 checkpoint。"""
        if isinstance(profile, RuntimeRequest):
            request = profile
        else:
            runtime_id = str(profile.id)
            entry = self.entries.get(runtime_id)
            if entry is None or self._manager is None:
                await asyncio.to_thread(
                    self._delete_persisted_checkpoint_thread,
                    profile.agent_home,
                    conversation_id,
                )
                return
            request = await self.prepare_request(profile)
        entry = self.entries.get(request.runtime_id)
        if entry is None or self._manager is None:
            await asyncio.to_thread(
                self._delete_persisted_checkpoint_thread,
                request.agent_home,
                conversation_id,
            )
            return
        await self._checkpoints.delete_loaded_thread(self._manager, entry, conversation_id)

    async def reconfigure(self, profile) -> None:
        await self.close_profile(str(profile.id))

    async def invalidate_profiles(self, profile_ids: set[str]) -> None:
        for profile_id in sorted(profile_ids):
            await self.close_profile(profile_id)

    async def close_profile(self, profile_id: str) -> None:
        await self._agents.close_profile(profile_id)

    async def close(self) -> None:
        try:
            await self._agents.close()
        finally:
            await self.observability.flush()


def create_runtime(
    settings: Settings,
    providers: ProviderService,
    observability,
) -> RuntimeAdapter:
    if settings.runtime == "fake":
        return FakeRuntime(settings)
    if settings.runtime == "octop":
        return OctopRuntime(settings, providers, observability)
    raise ValueError(f"未知 SYNCore_RUNTIME: {settings.runtime}")
