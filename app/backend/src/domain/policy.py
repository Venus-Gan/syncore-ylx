"""纯领域沙箱策略：权限收窄、root 校验与稳定 policy_hash。

本模块不访问文件系统、不解析 symlink，也不导入 runtime/adapter。root 的
绝对路径与词法安全检查在这里完成；真实路径与挂载校验属于 execution adapter。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Literal

SandboxMode = Literal["read_only", "workspace_write", "danger_full_access"]
NetworkMode = Literal["disabled", "enabled"]

_MODE_RANK: dict[SandboxMode, int] = {
    "read_only": 0,
    "workspace_write": 1,
    "danger_full_access": 2,
}
_NETWORK_MODES = frozenset({"disabled", "enabled"})

ALLOWED_TOOL_NAMES: tuple[str, ...] = (
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
    "ask_user_question",
    "ask_expert",
    "shell",
)


def allowed_tools_for_run(*, allow_shell: bool) -> tuple[str, ...]:
    """生产白名单是上限，未冻结工具链时不向模型提供 shell。"""
    return tuple(name for name in ALLOWED_TOOL_NAMES if name != "shell" or allow_shell)


DISABLED_TOOL_NAMES: tuple[str, ...] = (
    "bash",
    "execute",
    "task",
    "web_fetch",
    "web_search",
    "browser_use",
    "browser_click",
    "browser_type",
    "browser_screenshot",
    "desktop_screenshot",
    "send_file_to_user",
    "generate_image",
    "generate_video",
    "generate_3d",
    "read_env_file",
    "write_env_file",
    "agent_list",
    "ask_agent",
)
HITL_TOOL_NAMES: tuple[str, ...] = ("write_file", "edit_file", "delete")
SENSITIVE_PATH_PATTERNS: tuple[str, ...] = (
    "/etc/**",
    "/root/**",
    "/var/run/**",
    "/home/*/.ssh/**",
    "/home/*/.aws/**",
    "/.octop",
    "/.octop/**",
    "/**/.octop",
    "/**/.octop/**",
    "/.env",
    "/.env.*",
    "/**/.env",
    "/**/.env.*",
    "/**/id_rsa",
    "/**/id_rsa.*",
    "/**/*.pem",
    "/**/*.key",
    "/**/credentials.json",
    "/**/providers.yaml",
    "/**/providers.yml",
    "/**/secrets.json",
    "/**/secrets.json.bak",
    "/**/providers.yaml.import-*.bak",
    "/**/providers.yml.import-*.bak",
)


def is_sensitive_name(name: str, *, directory: bool) -> bool:
    if directory:
        return name.lower() in {".octop", ".ssh", ".aws", "secretstore"}
    return (
        name in {"credentials.json", "secrets.json", "secrets.json.bak", "providers.yaml", "providers.yml"}
        or name == ".env"
        or name.startswith((".env.", "id_rsa"))
        or name.endswith((".pem", ".key"))
    )


class PolicyNarrowingError(ValueError):
    """请求的策略超出上层权限；只能收窄，不能扩大。"""


@dataclass(frozen=True, slots=True)
class ExecutionLimits:
    """执行资源上限；None 表示该维度未设置额外上限。"""

    wall_seconds: float | None = None
    cpu_seconds: float | None = None
    memory_bytes: int | None = None
    process_count: int | None = None
    output_bytes: int | None = None

    def __post_init__(self) -> None:
        for item in fields(self):
            value = getattr(self, item.name)
            if value is not None and value <= 0:
                raise ValueError(f"ExecutionLimits.{item.name} 必须大于 0")


def _canonical_root(value: Path | str) -> Path:
    try:
        root = Path(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"策略 root 必须是绝对路径: {value}") from exc
    if not str(value).strip() or not root.is_absolute():
        raise ValueError(f"策略 root 必须是绝对路径: {value}")
    if ".." in root.parts:
        raise ValueError(f"策略 root 不允许包含 '..': {value}")
    return Path(root.as_posix())


def _canonical_roots(values: tuple[Path | str, ...]) -> tuple[Path, ...]:
    unique = {root.as_posix(): root for root in (_canonical_root(value) for value in values)}
    return tuple(unique[key] for key in sorted(unique))


def _within_any(root: Path, parents: tuple[Path, ...]) -> bool:
    return any(root == parent or root.is_relative_to(parent) for parent in parents)


def _roots_within(children: tuple[Path, ...], parents: tuple[Path, ...]) -> bool:
    return all(_within_any(child, parents) for child in children)


def _limit_within(child: float | int | None, parent: float | int | None) -> bool:
    if parent is None:
        return True
    return child is not None and child <= parent


def _limits_within(child: ExecutionLimits, parent: ExecutionLimits) -> bool:
    return all(_limit_within(getattr(child, item.name), getattr(parent, item.name)) for item in fields(ExecutionLimits))


@dataclass(frozen=True, slots=True)
class HostSecurityPolicy:
    """Host 当前工具/文件/审批安全底线，独立于 Octop adapter 类型。"""

    allowed_tools: tuple[str, ...] = ALLOWED_TOOL_NAMES
    disabled_tools: tuple[str, ...] = DISABLED_TOOL_NAMES
    hitl_tools: tuple[str, ...] = HITL_TOOL_NAMES
    allowed_decisions: tuple[str, ...] = ("approve", "reject")
    tool_guard_enabled: bool = True
    tool_guard_mode: str = "warn"
    filesystem_deny_paths: tuple[str, ...] = SENSITIVE_PATH_PATTERNS
    pii_enabled: bool = True
    pii_strategy: str = "mask"
    skill_scan_mode: str = "block"
    os_jail: bool = False
    workspace_boundary: str = "runtime_workspace_backend_root"

    def snapshot(self) -> dict[str, object]:
        """可审计策略摘要；字段与顺序保持既有公共内容等价。"""
        return {
            "allowed_tools": list(self.allowed_tools),
            "disabled_tools": list(self.disabled_tools),
            "hitl_tools": sorted(self.hitl_tools),
            "allowed_decisions": list(self.allowed_decisions),
            "tool_guard_enabled": self.tool_guard_enabled,
            "tool_guard_mode": self.tool_guard_mode,
            "filesystem_deny": list(self.filesystem_deny_paths),
            "pii_enabled": self.pii_enabled,
            "pii_strategy": self.pii_strategy,
            "os_jail": self.os_jail,
            "workspace_boundary": self.workspace_boundary,
        }


_HOST_SECURITY_POLICY = HostSecurityPolicy()


def host_security_policy() -> HostSecurityPolicy:
    return _HOST_SECURITY_POLICY


def security_snapshot() -> dict[str, object]:
    return host_security_policy().snapshot()


@dataclass(frozen=True, slots=True)
class SandboxPolicy:
    """一次执行的权限上限；所有路径均为词法绝对路径。"""

    mode: SandboxMode
    readable_roots: tuple[Path, ...]
    writable_roots: tuple[Path, ...]
    network: NetworkMode
    env_allowlist: frozenset[str]
    additional_toolchain_roots: tuple[Path, ...]
    limits: ExecutionLimits

    def __post_init__(self) -> None:
        if self.mode not in _MODE_RANK:
            raise ValueError(f"未知 SandboxPolicy.mode: {self.mode}")
        if self.network not in _NETWORK_MODES:
            raise ValueError(f"未知 SandboxPolicy.network: {self.network}")
        readable = _canonical_roots(self.readable_roots)
        writable = _canonical_roots(self.writable_roots)
        toolchain = _canonical_roots(self.additional_toolchain_roots)
        if self.mode == "read_only" and writable:
            raise ValueError("read_only 策略不能声明 writable_roots")
        if not _roots_within(writable, readable):
            raise ValueError("writable_roots 必须位于 readable_roots 内")
        object.__setattr__(self, "readable_roots", readable)
        object.__setattr__(self, "writable_roots", writable)
        object.__setattr__(self, "additional_toolchain_roots", toolchain)
        object.__setattr__(self, "env_allowlist", frozenset(str(name) for name in self.env_allowlist))

    def narrow(self, requested: SandboxPolicy) -> SandboxPolicy:
        """校验 requested 是 self 的子集，并原样返回该不可变策略。"""
        if not isinstance(requested, SandboxPolicy):
            raise TypeError("requested 必须是 SandboxPolicy")
        if _MODE_RANK[requested.mode] > _MODE_RANK[self.mode]:
            raise PolicyNarrowingError("策略不能扩大 mode")
        if not _roots_within(requested.readable_roots, self.readable_roots):
            raise PolicyNarrowingError("策略不能扩大 readable_roots")
        if not _roots_within(requested.writable_roots, self.writable_roots):
            raise PolicyNarrowingError("策略不能扩大 writable_roots")
        if not _roots_within(requested.additional_toolchain_roots, self.additional_toolchain_roots):
            raise PolicyNarrowingError("策略不能扩大 additional_toolchain_roots")
        if self.network == "disabled" and requested.network == "enabled":
            raise PolicyNarrowingError("策略不能扩大 network")
        if not requested.env_allowlist <= self.env_allowlist:
            raise PolicyNarrowingError("策略不能扩大 env_allowlist")
        if not _limits_within(requested.limits, self.limits):
            raise PolicyNarrowingError("策略不能扩大 limits")
        return requested


WORKSPACE_EXECUTION_LIMITS = ExecutionLimits(
    wall_seconds=300.0,
    cpu_seconds=120.0,
    memory_bytes=512 * 1024 * 1024,
    process_count=16,
    output_bytes=1024 * 1024,
)


def workspace_sandbox_policy(
    working_root: Path | str,
    *,
    additional_toolchain_roots: Sequence[Path | str] = (),
) -> SandboxPolicy:
    """Workspace 的默认执行上限：workspace_write、关闭网络、空 env。

    模型与执行调用方只能通过 SandboxPolicy.narrow 收窄，不能自行扩大。
    Host 只在冻结 ToolchainGrant 时把 grant roots 纳入策略；limits 显式给出，
    避免缺省 None 被误读成无限预算。
    """
    root = _canonical_root(working_root)
    return SandboxPolicy(
        mode="workspace_write",
        readable_roots=(root,),
        writable_roots=(root,),
        network="disabled",
        env_allowlist=frozenset(),
        additional_toolchain_roots=tuple(additional_toolchain_roots),
        limits=WORKSPACE_EXECUTION_LIMITS,
    )


def policy_hash(policy: SandboxPolicy) -> str:
    """返回稳定的策略指纹；只包含 allowlist 名称，不包含任何环境变量值。"""
    payload = {
        "version": 1,
        "mode": policy.mode,
        "readable_roots": [root.as_posix() for root in policy.readable_roots],
        "writable_roots": [root.as_posix() for root in policy.writable_roots],
        "network": policy.network,
        "env_allowlist": sorted(policy.env_allowlist),
        "additional_toolchain_roots": [root.as_posix() for root in policy.additional_toolchain_roots],
        "limits": {item.name: getattr(policy.limits, item.name) for item in fields(ExecutionLimits)},
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
