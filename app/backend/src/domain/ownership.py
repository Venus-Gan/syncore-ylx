"""运行时作用域：Workspace、WorkspaceExpert 与 Expert 的稳定执行身份。

作用域路径只能由受控调用方提供，并在创建时解析为真实路径；memory namespace
由所有权派生，WorkspaceExpert 与所属 Workspace 共用 namespace。本模块不创建
目录、不读取环境变量，也不持有 runtime 或进程对象。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from domain.policy import SandboxPolicy

RuntimeScopeKind = Literal["workspace", "workspace_expert", "expert"]
_RUNTIME_SCOPE_KINDS = frozenset({"workspace", "workspace_expert", "expert"})


def _require_identity(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"RuntimeScope.{field_name} 必须是非空稳定身份")
    return value


def _resolved_path(value: Path | str, field_name: str) -> Path:
    try:
        path = Path(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"RuntimeScope.{field_name} 必须是受控绝对路径: {value}") from exc
    if not str(value).strip() or not path.is_absolute():
        raise ValueError(f"RuntimeScope.{field_name} 必须是受控绝对路径: {value}")
    if ".." in path.parts:
        raise ValueError(f"RuntimeScope.{field_name} 不允许包含 '..': {value}")
    # 解析 symlink，确保校验身份与实际执行使用同一路径。
    resolved = path.resolve(strict=False)
    if not str(resolved).strip():
        raise ValueError(f"RuntimeScope.{field_name} 无法解析: {value}")
    return resolved


def _within(root: Path, roots: tuple[Path, ...]) -> bool:
    return any(root == parent or root.is_relative_to(parent) for parent in roots)


@dataclass(frozen=True, slots=True)
class RuntimeScope:
    """一次 RunAttempt 的只读执行作用域；策略是权限的唯一事实源。"""

    kind: RuntimeScopeKind
    id: str
    working_root: Path
    runtime_home: Path
    policy: SandboxPolicy
    workspace_id: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in _RUNTIME_SCOPE_KINDS:
            raise ValueError(f"未知 RuntimeScope.kind: {self.kind}")
        if not isinstance(self.policy, SandboxPolicy):
            raise TypeError("RuntimeScope.policy 必须是 SandboxPolicy")
        object.__setattr__(self, "id", _require_identity(self.id, "id"))
        working_root = _resolved_path(self.working_root, "working_root")
        runtime_home = _resolved_path(self.runtime_home, "runtime_home")
        object.__setattr__(self, "working_root", working_root)
        object.__setattr__(self, "runtime_home", runtime_home)
        if working_root == runtime_home:
            raise ValueError("RuntimeScope.working_root 与 runtime_home 不能相同")

        if self.kind == "workspace":
            workspace_id = _require_identity(self.workspace_id or self.id, "workspace_id")
            if workspace_id != self.id:
                raise ValueError("workspace 作用域的 workspace_id 必须与其稳定 id 一致")
            object.__setattr__(self, "workspace_id", workspace_id)
        elif self.kind == "workspace_expert":
            object.__setattr__(self, "workspace_id", _require_identity(self.workspace_id or "", "workspace_id"))
        elif self.workspace_id is not None:
            raise ValueError("expert 作用域不能声明 workspace_id")

        readable = tuple(root.resolve(strict=False) for root in self.policy.readable_roots)
        if not _within(working_root, readable):
            raise ValueError("RuntimeScope.working_root 必须位于 policy.readable_roots 内")
        if self.policy.mode == "workspace_write":
            writable = tuple(root.resolve(strict=False) for root in self.policy.writable_roots)
            if not _within(working_root, writable):
                raise ValueError("workspace_write 策略必须允许 RuntimeScope.working_root 写入")

    @property
    def memory_namespace(self) -> str:
        """由所有权派生的长期 memory namespace。"""
        if self.kind == "expert":
            return f"expert:{self.id}"
        return f"workspace:{self.workspace_id}"

    @classmethod
    def workspace(
        cls,
        *,
        workspace_id: str,
        working_root: Path | str,
        runtime_home: Path | str,
        policy: SandboxPolicy,
    ) -> RuntimeScope:
        return cls(
            kind="workspace",
            id=workspace_id,
            working_root=working_root,
            runtime_home=runtime_home,
            policy=policy,
            workspace_id=workspace_id,
        )

    @classmethod
    def workspace_expert(
        cls,
        *,
        workspace_expert_id: str,
        workspace_id: str,
        working_root: Path | str,
        runtime_home: Path | str,
        policy: SandboxPolicy,
    ) -> RuntimeScope:
        return cls(
            kind="workspace_expert",
            id=workspace_expert_id,
            working_root=working_root,
            runtime_home=runtime_home,
            policy=policy,
            workspace_id=workspace_id,
        )

    @classmethod
    def expert(
        cls,
        *,
        expert_id: str,
        working_root: Path | str,
        runtime_home: Path | str,
        policy: SandboxPolicy,
    ) -> RuntimeScope:
        return cls(
            kind="expert",
            id=expert_id,
            working_root=working_root,
            runtime_home=runtime_home,
            policy=policy,
        )


@dataclass(frozen=True, slots=True)
class WorkspaceExpertExecution:
    """已登记 WorkspaceExpert 的受控执行视图。

    实例在创建或显式同步时固定 Expert 版本和执行配置，执行时再应用实例覆盖。
    调用方必须显式继承当前 Workspace Run 的共享记忆命名空间。
    """

    workspace_expert_id: str
    workspace_id: str
    expert_id: str
    runtime_home: str
    workspace_root: str
    prompt: str
    model: str
    provider_id: str | None
    thinking: bool | None
    reasoning_level: str | None
    runtime_revision: int
    a2ui_enabled: bool
    workspace_expert_archived: bool
    expert_archived: bool
    workspace_archived: bool

    @property
    def has_complete_config(self) -> bool:
        return bool(self.prompt and self.model)
