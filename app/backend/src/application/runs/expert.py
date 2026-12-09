from __future__ import annotations

from types import SimpleNamespace


def effective_expert(expert, conversation):
    """应用层解析 Conversation 请求级覆盖；不依赖 persistence 的 ORM 类型。"""
    return SimpleNamespace(
        id=expert.id,
        workspace_id=expert.workspace_id,
        kind=expert.kind,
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
        runtime_revision=getattr(expert, "runtime_revision", 1),
        a2ui_enabled=bool(getattr(expert, "a2ui_enabled", True)),
    )
