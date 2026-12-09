from __future__ import annotations

from application.ports import ProfileLocks
from application.profiles.ports import ProfileBindings, ProfileReader, ProfileRuntime, ProfileWriter
from application.views import ProfileView
from errors import ConflictError


class ProfileQueries:
    """Profile 列表读取。"""

    def __init__(self, profiles: ProfileReader):
        self.profiles = profiles

    def list(self) -> list[ProfileView]:
        return self.profiles.list()


class ProfileCommands:
    """Profile 模型、推理档位与提示词更新。"""

    def __init__(
        self,
        profiles: ProfileReader,
        writer: ProfileWriter,
        runtime: ProfileRuntime,
        bindings: ProfileBindings,
        locks: ProfileLocks,
        default_model: str,
    ):
        self.profiles = profiles
        self.writer = writer
        self.runtime = runtime
        self.bindings = bindings
        self.locks = locks
        self.default_model = default_model

    async def update(
        self,
        profile_id: str,
        *,
        name: str | None,
        prompt: str | None,
        provider_id: str | None,
        provider_set: bool,
        model: str | None,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ProfileView:
        current = self.profiles.get(profile_id)
        if current.kind == "default":
            raise ConflictError(
                "profile_managed_by_workspace",
                "普通 Workspace 的运行配置请通过 workspace runtime-config API 修改",
            )
        next_model = model
        async with self.locks.locked_profiles({profile_id}):
            if provider_set:
                if provider_id is None:
                    next_model = model or self.default_model
                self.bindings.validate_binding(provider_id, next_model)
            next_provider = provider_id if provider_set else current.provider_id
            effective_model = next_model or current.model
            next_level = reasoning_level if reasoning_level_set else current.reasoning_level
            if next_provider is not None:
                self.bindings.validate_reasoning_level(next_provider, effective_model, next_level)
            profile = self.writer.update(
                profile_id,
                name,
                prompt,
                provider_id,
                next_model,
                provider_set,
                thinking,
                thinking_set,
                next_level,
                reasoning_level_set,
            )
            # 模型/thinking 选择是请求级覆盖；只有名称与提示词会改变 Runtime 配置。
            if name is not None or prompt is not None:
                await self.runtime.reconfigure(profile)
            return profile
