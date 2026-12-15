"""ChangeSet 的不可变领域值；只保存可持久事实，不保存临时 tree OID。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

ChangeSetBaselineKind = Literal["git_tree", "unavailable"]
ChangeSetFileStatus = Literal["added", "modified", "deleted", "renamed", "type_changed"]
ChangeSetLimitation = Literal[
    "non_git_workspace",
    "ignored_shell_writes",
    "submodule_unattributed",
    "baseline_lost",
    "finalize_failed",
    "patch_oversized",
]

_BASELINE_KINDS = frozenset({"git_tree", "unavailable"})
_FILE_STATUSES = frozenset({"added", "modified", "deleted", "renamed", "type_changed"})
_LIMITATION_ORDER = (
    "non_git_workspace",
    "ignored_shell_writes",
    "submodule_unattributed",
    "baseline_lost",
    "finalize_failed",
    "patch_oversized",
)
_LIMITATIONS = frozenset(_LIMITATION_ORDER)


def _identity(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} 必须是非空关联 ID")
    return value


def _hash(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or len(value) not in {40, 64}
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ValueError(f"{field_name} 必须是 Git 对象十六进制摘要或 None")
    return value


def _count(value: int | None, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} 必须是非负整数或 None")
    return value


def _relative_path(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise ValueError(f"{field_name} 必须是非空 POSIX 相对路径")
    if value.startswith("/") or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError(f"{field_name} 必须是工作根内的规范化相对路径")
    return value


@dataclass(frozen=True, slots=True)
class ChangeSetFile:
    """一个相对工作根的改动；hash 是内容级 Git blob 摘要，不是临时树 ID。"""

    path: str
    status: ChangeSetFileStatus
    old_path: str | None = None
    binary: bool = False
    oversized: bool = False
    before_hash: str | None = None
    after_hash: str | None = None
    before_bytes: int | None = None
    after_bytes: int | None = None
    additions: int = 0
    deletions: int = 0

    def __post_init__(self) -> None:
        if self.status not in _FILE_STATUSES:
            raise ValueError(f"未知 ChangeSetFile.status: {self.status}")
        object.__setattr__(self, "path", _relative_path(self.path, "ChangeSetFile.path"))
        if self.old_path is not None:
            object.__setattr__(self, "old_path", _relative_path(self.old_path, "ChangeSetFile.old_path"))
            if self.old_path == self.path:
                raise ValueError("ChangeSetFile.old_path 不能与 path 相同")
        if self.status == "renamed" and self.old_path is None:
            raise ValueError("renamed 文件必须提供 old_path")
        if self.status != "renamed" and self.old_path is not None:
            raise ValueError("只有 renamed 文件可以带 old_path")
        if not isinstance(self.binary, bool) or not isinstance(self.oversized, bool):
            raise ValueError("ChangeSetFile.binary 与 oversized 必须是布尔值")
        object.__setattr__(self, "before_hash", _hash(self.before_hash, "ChangeSetFile.before_hash"))
        object.__setattr__(self, "after_hash", _hash(self.after_hash, "ChangeSetFile.after_hash"))
        object.__setattr__(self, "before_bytes", _count(self.before_bytes, "ChangeSetFile.before_bytes"))
        object.__setattr__(self, "after_bytes", _count(self.after_bytes, "ChangeSetFile.after_bytes"))
        if (self.before_hash is None) is not (self.before_bytes is None):
            raise ValueError("ChangeSetFile.before_hash 与 before_bytes 必须同时存在或缺失")
        if (self.after_hash is None) is not (self.after_bytes is None):
            raise ValueError("ChangeSetFile.after_hash 与 after_bytes 必须同时存在或缺失")
        if self.status == "added" and (self.before_hash is not None or self.after_hash is None):
            raise ValueError("added 文件只能有 after 内容")
        if self.status == "deleted" and (self.before_hash is None or self.after_hash is not None):
            raise ValueError("deleted 文件只能有 before 内容")
        if self.status in {"modified", "renamed", "type_changed"} and (
            self.before_hash is None or self.after_hash is None
        ):
            raise ValueError(f"{self.status} 文件必须同时有 before 与 after 内容")
        for field_name in ("additions", "deletions"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"ChangeSetFile.{field_name} 必须是非负整数")
        if (self.binary or self.oversized) and (self.additions or self.deletions):
            raise ValueError("binary/oversized 文件不得伪造行级统计")


@dataclass(frozen=True, slots=True)
class ChangeSetSummary:
    """文件与行的确定性汇总，不包含模型生成的说明文字。"""

    files: int
    added: int
    modified: int
    deleted: int
    renamed: int
    type_changed: int
    binary: int
    oversized: int
    additions: int
    deletions: int


def summarize(files: tuple[ChangeSetFile, ...]) -> ChangeSetSummary:
    return ChangeSetSummary(
        files=len(files),
        added=sum(item.status == "added" for item in files),
        modified=sum(item.status == "modified" for item in files),
        deleted=sum(item.status == "deleted" for item in files),
        renamed=sum(item.status == "renamed" for item in files),
        type_changed=sum(item.status == "type_changed" for item in files),
        binary=sum(item.binary for item in files),
        oversized=sum(item.oversized for item in files),
        additions=sum(item.additions for item in files),
        deletions=sum(item.deletions for item in files),
    )


@dataclass(frozen=True, slots=True)
class ChangeSet:
    """一次 Attempt 的持久变化事实；patch 与摘要足以脱离 scratch object store 使用。"""

    change_set_id: str
    run_id: str
    attempt_id: str
    execution_id: str
    baseline_kind: ChangeSetBaselineKind
    baseline_digest: str
    baseline_created_at: str
    files: tuple[ChangeSetFile, ...]
    complete: bool
    limitations: tuple[ChangeSetLimitation, ...]
    patch: bytes = field(repr=False)
    patch_sha256: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.change_set_id, str)
            or len(self.change_set_id) != 32
            or any(char not in "0123456789abcdef" for char in self.change_set_id)
        ):
            raise ValueError("ChangeSet.change_set_id 必须是 32 位小写十六进制")
        for field_name in ("run_id", "attempt_id", "execution_id"):
            object.__setattr__(self, field_name, _identity(getattr(self, field_name), f"ChangeSet.{field_name}"))
        if self.baseline_kind not in _BASELINE_KINDS:
            raise ValueError(f"未知 ChangeSet.baseline_kind: {self.baseline_kind}")
        if not isinstance(self.complete, bool):
            raise ValueError("ChangeSet.complete 必须是布尔值")
        if not isinstance(self.patch, bytes):
            raise TypeError("ChangeSet.patch 必须是 bytes")
        if len(self.patch_sha256) != 64 or any(char not in "0123456789abcdef" for char in self.patch_sha256):
            raise ValueError("ChangeSet.patch_sha256 必须是小写 SHA-256")
        if self.patch_sha256 != hashlib.sha256(self.patch).hexdigest():
            raise ValueError("ChangeSet.patch_sha256 与 patch 不一致")
        try:
            created = datetime.fromisoformat(self.baseline_created_at)
        except (TypeError, ValueError) as exc:
            raise ValueError("ChangeSet.baseline_created_at 必须是 ISO 8601 时间") from exc
        if created.tzinfo is None:
            raise ValueError("ChangeSet.baseline_created_at 必须带时区")

        if self.baseline_kind == "git_tree":
            if len(self.baseline_digest) != 64 or any(char not in "0123456789abcdef" for char in self.baseline_digest):
                raise ValueError("git_tree 基线摘要必须是小写 SHA-256")
            if "non_git_workspace" in self.limitations:
                raise ValueError("Git 基线不能声明 non_git_workspace")
        else:
            if self.baseline_digest:
                raise ValueError("unavailable 基线不能有摘要")
            if self.complete:
                raise ValueError("unavailable 基线不能声明完整")
            if not {"non_git_workspace", "baseline_lost", "finalize_failed"} & set(self.limitations):
                raise ValueError("unavailable 基线必须声明 non_git_workspace、baseline_lost 或 finalize_failed")
            if self.files or self.patch:
                raise ValueError("unavailable 基线不能伪造文件或 patch")
        unknown = set(self.limitations) - _LIMITATIONS
        if unknown:
            raise ValueError(f"未知 ChangeSet limitation: {sorted(unknown)}")
        if len(set(self.limitations)) != len(self.limitations):
            raise ValueError("ChangeSet.limitations 不得重复")
        object.__setattr__(
            self,
            "limitations",
            tuple(item for item in _LIMITATION_ORDER if item in self.limitations),
        )

        files = tuple(sorted(self.files, key=lambda item: item.path))
        if len({item.path for item in files}) != len(files):
            raise ValueError("ChangeSet.files 的 path 必须唯一")
        object.__setattr__(self, "files", files)

    @property
    def summary(self) -> ChangeSetSummary:
        return summarize(self.files)


@dataclass(frozen=True, slots=True)
class ChangeSetSeries:
    """一个 Run 的多 Attempt 证据；aggregate 用首基线对比最后 after。"""

    run_id: str
    attempts: tuple[ChangeSet, ...]
    aggregate: ChangeSet

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_id", _identity(self.run_id, "ChangeSetSeries.run_id"))
        if not self.attempts:
            raise ValueError("ChangeSetSeries.attempts 不能为空")
        if len({item.attempt_id for item in self.attempts}) != len(self.attempts):
            raise ValueError("ChangeSetSeries.attempts 的 attempt_id 必须唯一")
        if any(item.run_id != self.run_id for item in self.attempts):
            raise ValueError("ChangeSetSeries.attempts 必须属于同一 Run")
        if self.aggregate.run_id != self.run_id:
            raise ValueError("ChangeSetSeries.aggregate 必须属于同一 Run")
        if self.aggregate.attempt_id != self.attempts[-1].attempt_id:
            raise ValueError("ChangeSetSeries.aggregate 必须关联最后一个 Attempt")
        if (
            self.aggregate.baseline_kind == "git_tree"
            and self.aggregate.baseline_digest != self.attempts[0].baseline_digest
        ):
            raise ValueError("ChangeSetSeries.aggregate 必须使用首个 Attempt 基线")
        if self.aggregate.complete and not all(item.complete for item in self.attempts):
            raise ValueError("存在不完整 Attempt 时 aggregate 不能声明完整")
