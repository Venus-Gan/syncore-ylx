from __future__ import annotations

import pytest
from octop_harness import ModelConfig, ProviderConfig
from octop_harness.llm.factory import build_chat_model

from reasoning import apply_reasoning_level


def make_model(protocol: str, api_mode: str = "chat_completions"):
    provider = ProviderConfig(
        id="reasoning-test",
        name="Reasoning Test",
        protocol=protocol,
        base_url="https://reasoning.example.test/v1",
        api_key="placeholder",
        models=[ModelConfig(id="model-a", api_mode=api_mode)],
    )
    return build_chat_model(provider, provider.models[0])


def test_openai_chat_maps_reasoning_effort():
    model = make_model("openai")

    apply_reasoning_level(model, "openai", "chat_completions", "high")

    assert model.extra_body == {"reasoning_effort": "high"}


def test_openai_responses_maps_reasoning_object():
    model = make_model("openai", "responses")

    apply_reasoning_level(model, "openai", "responses", "xhigh")

    assert model.extra_body == {"reasoning": {"effort": "xhigh"}}


def test_anthropic_maps_effort_and_disabled_thinking():
    model = make_model("anthropic")

    apply_reasoning_level(model, "anthropic", "chat_completions", "high")
    assert model.reasoning_effort == "high"

    apply_reasoning_level(model, "anthropic", "chat_completions", "off")
    assert model.thinking == {"type": "disabled"}


def test_unknown_reasoning_level_is_rejected():
    model = make_model("openai")

    with pytest.raises(ValueError, match="reasoning_level"):
        apply_reasoning_level(model, "openai", "chat_completions", "not-a-level")
