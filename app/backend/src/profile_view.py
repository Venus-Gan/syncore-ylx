from __future__ import annotations

from types import SimpleNamespace


def effective_profile(profile, conversation):
    """Return a detached profile view with conversation-level model overrides."""
    return SimpleNamespace(
        id=profile.id,
        workspace_id=profile.workspace_id,
        kind=profile.kind,
        name=profile.name,
        model=conversation.model or profile.model,
        provider_id=conversation.provider_id if conversation.provider_id is not None else profile.provider_id,
        thinking=conversation.thinking if conversation.thinking is not None else profile.thinking,
        reasoning_level=(
            conversation.reasoning_level if conversation.reasoning_level is not None else profile.reasoning_level
        ),
        prompt=profile.prompt,
        workspace=profile.workspace,
        agent_home=profile.agent_home,
        runtime_revision=getattr(profile, "runtime_revision", 1),
        a2ui_enabled=bool(getattr(profile, "a2ui_enabled", True)),
    )
