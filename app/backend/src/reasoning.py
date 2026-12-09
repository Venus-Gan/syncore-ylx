"""受控 Reasoning 参数适配：只在单个模型实例上工作，不改变 Octop 全局配置。"""

from __future__ import annotations

from errors import ValidationError

REASONING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")


def resolve_reasoning_level(meta, requested: str | None) -> str | None:
    """返回模型默认档或用户选择；不支持的显式档位统一变成 422。"""
    if requested is None:
        return meta.default_reasoning_level
    if requested not in meta.reasoning_levels:
        raise ValidationError("reasoning_level_unsupported", f"reasoning_level {requested} 不受模型 {meta.id} 支持")
    return requested


def apply_reasoning_level(model, protocol: str, api_mode: str, level: str | None) -> None:
    """把统一档位映射为协议字段；未知协议或档位必须显式失败。"""
    if level is None:
        return
    if level not in REASONING_LEVELS:
        raise ValueError(f"reasoning_level 不受支持：{level}")
    if protocol == "openai":
        extra_body = dict(getattr(model, "extra_body", None) or {})
        if api_mode == "responses":
            extra_body["reasoning"] = {"effort": "none" if level == "off" else level}
        else:
            extra_body["reasoning_effort"] = "none" if level == "off" else level
        model.extra_body = extra_body
        return
    if protocol == "anthropic":
        if level == "off":
            model.thinking = {"type": "disabled"}
            model.reasoning_effort = None
        else:
            model.reasoning_effort = level
        return
    raise ValueError(f"reasoning_level 不支持协议：{protocol}")
