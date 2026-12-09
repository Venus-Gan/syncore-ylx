from __future__ import annotations

from application.experts.ports import ExpertReader, ExpertRuntime, ExpertWriter
from application.ports import RuntimeLocks
from application.providers.ports import ProviderBindings
from application.views import ExpertView


class ExpertQueries:
    """用户 Expert 的列表与读取；default Workspace 配置不属于本资源。"""

    def __init__(self, experts: ExpertReader):
        self.experts = experts

    def list(self) -> list[ExpertView]:
        return self.experts.list()

    def get(self, expert_id: str) -> ExpertView:
        return self.experts.get(expert_id)


class ExpertCommands:
    """Expert 名称、提示词与运行绑定的更新；活动 Run 冲突由 Store 保证。"""

    def __init__(
        self,
        experts: ExpertReader,
        writer: ExpertWriter,
        runtime: ExpertRuntime,
        bindings: ProviderBindings,
        locks: RuntimeLocks,
        default_model: str,
    ):
        self.experts = experts
        self.writer = writer
        self.runtime = runtime
        self.bindings = bindings
        self.locks = locks
        self.default_model = default_model

    async def update(
        self,
        expert_id: str,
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
    ) -> ExpertView:
        current = self.experts.get(expert_id)
        next_model = model
        async with self.locks.locked_runtimes({expert_id}):
            if provider_set:
                if provider_id is None:
                    next_model = model or self.default_model
                self.bindings.validate_binding(provider_id, next_model)
            next_provider = provider_id if provider_set else current.provider_id
            effective_model = next_model or current.model
            next_level = reasoning_level if reasoning_level_set else current.reasoning_level
            if next_provider is not None:
                self.bindings.validate_reasoning_level(next_provider, effective_model, next_level)
            expert = self.writer.update(
                expert_id,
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
            # 名称与提示词会改变 Runtime 装配；模型选择是请求级覆盖。
            if name is not None or prompt is not None:
                await self.runtime.reconfigure(expert_id)
            return expert
