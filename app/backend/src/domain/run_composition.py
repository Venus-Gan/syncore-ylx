"""请求级 RunComposition：Run 创建时冻结的对执行者和参与者意图。

next_composition 是可编辑草稿，RunComposition 只在 Run 准入时生成一次并被 Run 与
ExecutionSnapshot 共同引用。对象自带内容 hash，读取历史 JSON 时必须重新计算，
防止数据库中的字段被局部改写却没有新事实。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, cast

PrimaryKind = Literal["workspace", "workspace_expert", "expert"]
PRIMARY_KINDS: frozenset[str] = frozenset({"workspace", "workspace_expert", "expert"})
_HASH_KEYS = (
    "primary_kind",
    "primary_id",
    "participant_workspace_expert_ids",
    "requested_revision",
    "created_at",
)


def _clean_identity(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"RunComposition.{field} 必须是非空字符串")
    return value.strip()


def _clean_participant_ids(values: Iterable[Any]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, dict)):
        raise ValueError("RunComposition.participant_workspace_expert_ids 必须是 ID 列表")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        clean = _clean_identity(value, "participant_workspace_expert_ids")
        if clean in seen:
            continue
        seen.add(clean)
        result.append(clean)
    return tuple(result)


def _checked_revision(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("RunComposition.requested_revision 必须是正整数")
    return value


def _canonical_hash(payload: dict[str, Any]) -> str:
    canonical = {key: payload[key] for key in _HASH_KEYS}
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class RunComposition:
    primary_kind: PrimaryKind
    primary_id: str
    participant_workspace_expert_ids: tuple[str, ...]
    requested_revision: int
    created_at: str
    hash: str = ""
    # 0021–0026 的历史 Run 没有参与者快照；只允许迁移回填使用该兼容形状。
    allow_orphan_primary: bool = field(default=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.primary_kind not in PRIMARY_KINDS:
            raise ValueError(f"未知 RunComposition.primary_kind: {self.primary_kind}")
        object.__setattr__(self, "primary_id", _clean_identity(self.primary_id, "primary_id"))
        object.__setattr__(
            self,
            "participant_workspace_expert_ids",
            _clean_participant_ids(self.participant_workspace_expert_ids),
        )
        object.__setattr__(self, "requested_revision", _checked_revision(self.requested_revision))
        object.__setattr__(self, "created_at", _clean_identity(self.created_at, "created_at"))
        participants = self.participant_workspace_expert_ids
        if (
            self.primary_kind == "workspace_expert"
            and not self.allow_orphan_primary
            and self.primary_id not in participants
        ):
            raise ValueError("RunComposition 主执行者必须是参与者")
        if self.primary_kind == "expert" and participants:
            raise ValueError("RunComposition Expert 直属组合不能包含参与者")
        expected = _canonical_hash(self._payload(include_hash=False))
        if self.hash:
            if len(self.hash) != 64 or any(ch not in "0123456789abcdef" for ch in self.hash):
                raise ValueError("RunComposition.hash 必须是 SHA-256 十六进制")
            if self.hash != expected:
                raise ValueError("RunComposition.hash 与组合内容不一致")
        else:
            object.__setattr__(self, "hash", expected)

    def _payload(self, *, include_hash: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "primary_kind": self.primary_kind,
            "primary_id": self.primary_id,
            "participant_workspace_expert_ids": list(self.participant_workspace_expert_ids),
            "requested_revision": self.requested_revision,
            "created_at": self.created_at,
        }
        if include_hash:
            payload["hash"] = self.hash
        return payload

    def to_dict(self) -> dict[str, Any]:
        return self._payload(include_hash=True)

    @classmethod
    def create(
        cls,
        *,
        primary_kind: str,
        primary_id: str,
        participant_workspace_expert_ids: Iterable[str],
        requested_revision: int,
        created_at: str,
    ) -> RunComposition:
        return cls(
            primary_kind=cast(PrimaryKind, primary_kind),
            primary_id=primary_id,
            participant_workspace_expert_ids=tuple(participant_workspace_expert_ids),
            requested_revision=requested_revision,
            created_at=created_at,
        )

    @classmethod
    def legacy(
        cls,
        *,
        scope_kind: str | None,
        scope_id: str | None,
        requested_revision: int,
        created_at: str,
    ) -> RunComposition:
        kind = scope_kind if scope_kind in PRIMARY_KINDS else "workspace"
        identity = scope_id or ""
        if not identity.strip():
            raise ValueError("RunComposition.legacy 需要稳定 scope id")
        return cls(
            primary_kind=cast(PrimaryKind, kind),
            primary_id=identity,
            participant_workspace_expert_ids=(),
            requested_revision=max(1, requested_revision),
            created_at=created_at,
            allow_orphan_primary=True,
        )

    @classmethod
    def from_dict(cls, value: Any) -> RunComposition:
        if not isinstance(value, dict):
            raise ValueError("RunComposition JSON 必须是对象")
        try:
            participants = value["participant_workspace_expert_ids"]
            if not isinstance(participants, list):
                raise ValueError("RunComposition.participant_workspace_expert_ids 必须是列表")
            return cls(
                primary_kind=cast(PrimaryKind, value["primary_kind"]),
                primary_id=value["primary_id"],
                participant_workspace_expert_ids=tuple(participants),
                requested_revision=value["requested_revision"],
                created_at=value["created_at"],
                hash=value["hash"],
                allow_orphan_primary=value["primary_kind"] == "workspace_expert" and not participants,
            )
        except KeyError as exc:
            raise ValueError(f"RunComposition 缺少字段: {exc.args[0]}") from exc


@dataclass(frozen=True, slots=True)
class CompositionParticipant:
    """冻结参与者前从持久化关系解析的最小校验视图。"""

    workspace_expert_id: str
    workspace_id: str
    instance_archived: bool
    expert_archived: bool


def validate_composition_participants(
    composition: RunComposition,
    *,
    workspace_id: str,
    roster: Iterable[CompositionParticipant],
) -> None:
    """参与者必须来自同一 Workspace、属于当前 roster 且实例/Expert 未归档。"""

    by_id = {item.workspace_expert_id: item for item in roster}
    for participant_id in composition.participant_workspace_expert_ids:
        participant = by_id.get(participant_id)
        if participant is None:
            raise ValueError("RunComposition 参与者没有加入 Conversation")
        if participant.workspace_id != workspace_id:
            raise ValueError("RunComposition 参与者不属于同一 Workspace")
        if participant.instance_archived:
            raise ValueError("RunComposition 参与者实例已归档")
        if participant.expert_archived:
            raise ValueError("RunComposition 参与者 Expert 已归档")
