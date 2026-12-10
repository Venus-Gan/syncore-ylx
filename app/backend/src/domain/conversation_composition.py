"""Conversation.next_composition 的最小安全规范化。

草稿只允许两个固定键：一个主执行者与有序、去重的参与者列表。主执行者必须是
参与者之一；空草稿统一存为 NULL。历史或异常行读取时按同一规则宽松归一，
写入时由应用层严格校验，避免把未知 JSON 键带入执行路径。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

PRIMARY_KEY = "primary_workspace_expert_id"
PARTICIPANTS_KEY = "participant_workspace_expert_ids"


def _clean_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    clean = value.strip()
    return clean or None


def _clean_ids(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        clean = _clean_id(value)
        if clean is None or clean in seen:
            continue
        seen.add(clean)
        result.append(clean)
    return result


def normalize_next_composition(
    primary_workspace_expert_id: str | None,
    participant_workspace_expert_ids: Iterable[str],
) -> dict[str, Any] | None:
    """严格生成规范草稿；无效主执行者抛 ValueError。"""

    participants = _clean_ids(participant_workspace_expert_ids)
    primary = _clean_id(primary_workspace_expert_id)
    if primary is not None and primary not in participants:
        raise ValueError("主执行者必须同时是参与者")
    if primary is None and not participants:
        return None
    return {
        PRIMARY_KEY: primary,
        PARTICIPANTS_KEY: participants,
    }


def stored_next_composition(value: Any) -> dict[str, Any] | None:
    """读取历史 JSON 时丢弃未知键、重复项和缺失主执行者，不修改数据库。"""

    if not isinstance(value, dict):
        return None
    raw_participants = value.get(PARTICIPANTS_KEY)
    participants = _clean_ids(raw_participants) if isinstance(raw_participants, list) else []
    primary = _clean_id(value.get(PRIMARY_KEY))
    if primary not in participants:
        primary = None
    try:
        return normalize_next_composition(primary, participants)
    except ValueError:
        return None


def composition_participant_ids(value: Any) -> list[str]:
    normalized = stored_next_composition(value)
    return list(normalized[PARTICIPANTS_KEY]) if normalized else []


def composition_primary_id(value: Any) -> str | None:
    normalized = stored_next_composition(value)
    return normalized[PRIMARY_KEY] if normalized else None


def filter_composition(value: Any, allowed_ids: set[str]) -> dict[str, Any] | None:
    """按当前参与关系收敛草稿；用于 attach/detach/实例归档后的安全维护。"""

    participant_ids = [item for item in composition_participant_ids(value) if item in allowed_ids]
    primary = composition_primary_id(value)
    if primary not in participant_ids:
        primary = None
    return normalize_next_composition(primary, participant_ids)
