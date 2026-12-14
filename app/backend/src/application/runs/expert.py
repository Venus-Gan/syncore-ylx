from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EffectiveExpert:
    """Conversation 请求级覆盖后的 Runtime 装配视图。

    字段直接来自 RuntimeIdentity；`workspace` 是受管工作根，`runtime_id` 才是运行
    身份。`id` 仅作为既有 RuntimeAdapter 协议别名保留。
    """

    runtime_id: str
    workspace_id: str
    scope_kind: str
    scope_id: str
    kind: str
    name: str
    model: str
    provider_id: str | None
    thinking: bool | None
    reasoning_level: str | None
    prompt: str
    workspace: str
    agent_home: str
    runtime_revision: int
    a2ui_enabled: bool
    memory_namespace: str

    @property
    def id(self) -> str:
        return self.runtime_id


def effective_expert(expert, conversation) -> EffectiveExpert:
    """应用层解析 Conversation 请求级覆盖；不依赖 persistence 的 ORM 类型。"""
    return EffectiveExpert(
        runtime_id=expert.runtime_id,
        workspace_id=expert.workspace_id,
        scope_kind=expert.scope_kind,
        scope_id=expert.scope_id,
        kind=expert.scope_kind,
        name=expert.name,
        model=conversation.model or expert.model,
        provider_id=conversation.provider_id if conversation.provider_id is not None else expert.provider_id,
        thinking=conversation.thinking if conversation.thinking is not None else expert.thinking,
        reasoning_level=(
            conversation.reasoning_level if conversation.reasoning_level is not None else expert.reasoning_level
        ),
        prompt=expert.prompt,
        workspace=expert.workspace,
        agent_home=expert.agent_home,
        runtime_revision=expert.runtime_revision,
        a2ui_enabled=bool(expert.a2ui_enabled),
        memory_namespace=expert.memory_namespace,
    )
