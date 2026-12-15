"""纯领域 ToolchainGrant manifest；不访问文件系统，也不执行 doctor。"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

SCHEMA_VERSION = 1
# Host 只能逐项投影系统命令。语言运行时仍使用其显式声明的只读安装根。
SYSTEM_BIN_DIRS = frozenset(
    Path(p) for p in ("/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/local/bin", "/usr/local/sbin")
)
COMMAND_MOUNT = Path("/opt/h3-bin")
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_TOOL_NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]*")
_SENSITIVE_ENV_NAMES = frozenset(
    {"AUTHORIZATION", "COOKIE", "SSH_AUTH_SOCK", "ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "NO_PROXY"}
)


class ToolchainUnavailable(RuntimeError):
    """统一失败关闭错误；调用方只依赖稳定错误码。"""

    code = "toolchain_unavailable"


def _absolute_path(value: Path | str, field: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{field} 必须是 canonical 绝对路径")
    return path


def _non_empty(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
        raise ValueError(f"{field} 必须是非空单行字符串")
    return value


def _sha256(value: str, field: str) -> str:
    if not isinstance(value, str) or not _SHA256_PATTERN.fullmatch(value):
        raise ValueError(f"{field} 必须是 64 位小写 sha256")
    return value


@dataclass(frozen=True, slots=True)
class ToolchainExecutable:
    """一次 doctor 观察到并可复核的单个工具事实。"""

    name: str
    host_realpath: Path
    mount_path: Path
    version: str
    sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _TOOL_NAME_PATTERN.fullmatch(self.name):
            raise ValueError("executable name 必须是小写工具名")
        object.__setattr__(self, "host_realpath", _absolute_path(self.host_realpath, "host_realpath"))
        object.__setattr__(self, "mount_path", _absolute_path(self.mount_path, "mount_path"))
        if self.host_realpath == self.mount_path and self.host_realpath == Path(self.host_realpath.anchor):
            raise ValueError("host_realpath 不能是文件系统根")
        if self.mount_path == Path(self.mount_path.anchor):
            raise ValueError("mount_path 不能是文件系统根")
        _non_empty(self.version, "version")
        _sha256(self.sha256, "sha256")

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "host_realpath": self.host_realpath.as_posix(),
            "mount_path": self.mount_path.as_posix(),
            "version": self.version,
            "sha256": self.sha256,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ToolchainExecutable:
        return cls(
            name=str(payload["name"]),
            host_realpath=Path(str(payload["host_realpath"])),
            mount_path=Path(str(payload["mount_path"])),
            version=str(payload["version"]),
            sha256=str(payload["sha256"]),
        )


@dataclass(frozen=True, slots=True)
class ToolchainRoot:
    """只读工具链根；首版 mount 与宿主路径镜像。"""

    host_realpath: Path
    mount_path: Path
    read_only: Literal[True] = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "host_realpath", _absolute_path(self.host_realpath, "host_realpath"))
        object.__setattr__(self, "mount_path", _absolute_path(self.mount_path, "mount_path"))
        if self.read_only is not True:
            raise ValueError("ToolchainRoot.read_only 首版必须为 true")
        if self.host_realpath == Path(self.host_realpath.anchor):
            raise ValueError("toolchain root 不能是文件系统根")
        if self.mount_path == Path(self.mount_path.anchor):
            raise ValueError("toolchain root mount path 不能是文件系统根")

    def to_dict(self) -> dict[str, str | bool]:
        return {
            "host_realpath": self.host_realpath.as_posix(),
            "mount_path": self.mount_path.as_posix(),
            "read_only": True,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ToolchainRoot:
        return cls(
            host_realpath=Path(str(payload["host_realpath"])),
            mount_path=Path(str(payload["mount_path"])),
            read_only=payload.get("read_only", True) is True,
        )


@dataclass(frozen=True, slots=True)
class ToolchainGrant:
    """不可变工具链授权；manifest_hash 绑定除审计身份外的全部事实。"""

    grant_id: str
    created_at: str
    toolchain_version: str
    declared: Mapping[str, str]
    executables: tuple[ToolchainExecutable, ...]
    roots: tuple[ToolchainRoot, ...]
    path: tuple[Path, ...]
    env: Mapping[str, str]
    schema_version: int = SCHEMA_VERSION
    manifest_hash: str = ""

    def __post_init__(self) -> None:
        _non_empty(self.grant_id, "grant_id")
        _non_empty(self.created_at, "created_at")
        _non_empty(self.toolchain_version, "toolchain_version")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"schema_version 必须为 {SCHEMA_VERSION}")
        executables = tuple(sorted(self.executables, key=lambda item: item.name))
        roots = tuple(sorted(self.roots, key=lambda item: item.mount_path.as_posix()))
        path = tuple(_absolute_path(item, "path") for item in self.path)
        declared = MappingProxyType(
            {str(key): _non_empty(value, "declared version") for key, value in self.declared.items()}
        )
        env = MappingProxyType({str(key): _non_empty(value, "env value") for key, value in self.env.items()})
        if not executables or not roots or not path:
            raise ValueError("grant 至少需要一个 executable、root 和 path")
        _validate_manifest_facts(executables, roots, path, declared, env)
        object.__setattr__(self, "executables", executables)
        object.__setattr__(self, "roots", roots)
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "declared", declared)
        object.__setattr__(self, "env", env)
        expected_hash = hashlib.sha256(self.canonical_bytes()).hexdigest()
        if self.manifest_hash and (
            not _SHA256_PATTERN.fullmatch(self.manifest_hash) or self.manifest_hash != expected_hash
        ):
            raise ValueError("manifest_hash 与 manifest 内容不一致")
        object.__setattr__(self, "manifest_hash", expected_hash)

    @classmethod
    def create(
        cls,
        *,
        grant_id: str,
        created_at: str,
        toolchain_version: str,
        declared: Mapping[str, str],
        executables: Sequence[ToolchainExecutable],
        roots: Sequence[ToolchainRoot],
        path: Sequence[Path],
        env: Mapping[str, str],
    ) -> ToolchainGrant:
        values = {
            "grant_id": grant_id,
            "created_at": created_at,
            "toolchain_version": toolchain_version,
            "declared": declared,
            "executables": tuple(executables),
            "roots": tuple(roots),
            "path": tuple(path),
            "env": env,
        }
        unsigned = cls(manifest_hash="", **values)
        return cls(manifest_hash=unsigned.manifest_hash, **values)

    def canonical_payload(self) -> dict[str, object]:
        """返回参与 manifest hash 的规范化对象；不含 grant_id/created_at。"""
        return {
            "schema_version": self.schema_version,
            "toolchain_version": self.toolchain_version,
            "declared": dict(sorted(self.declared.items())),
            "executables": [
                {
                    "name": item.name,
                    "host_realpath": item.host_realpath.as_posix(),
                    "mount_path": item.mount_path.as_posix(),
                    "version": item.version,
                    "sha256": item.sha256,
                }
                for item in sorted(self.executables, key=lambda item: item.name)
            ],
            "roots": [
                {
                    "host_realpath": item.host_realpath.as_posix(),
                    "mount_path": item.mount_path.as_posix(),
                    "read_only": True,
                }
                for item in sorted(self.roots, key=lambda item: item.mount_path.as_posix())
            ],
            "path": [item.as_posix() for item in self.path],
            "env": dict(sorted(self.env.items())),
        }

    def canonical_bytes(self) -> bytes:
        return json.dumps(self.canonical_payload(), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )

    def verify_integrity(self) -> None:
        """重新计算 hash；调用方可在 spawn 前再次失败关闭。"""
        expected = hashlib.sha256(self.canonical_bytes()).hexdigest()
        if expected != self.manifest_hash:
            raise ToolchainUnavailable("grant manifest hash 已变化")

    def to_dict(self) -> dict[str, Any]:
        """完整审计快照；仅用于 Host 持久化/复核，不直接暴露给模型。"""
        return {
            "schema_version": self.schema_version,
            "grant_id": self.grant_id,
            "created_at": self.created_at,
            "toolchain_version": self.toolchain_version,
            "declared": dict(sorted(self.declared.items())),
            "executables": [item.to_dict() for item in self.executables],
            "roots": [item.to_dict() for item in self.roots],
            "path": [item.as_posix() for item in self.path],
            "env": dict(sorted(self.env.items())),
            "manifest_hash": self.manifest_hash,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ToolchainGrant:
        """从持久化 JSON 恢复；缺字段、hash 不符或空清单都失败关闭。"""
        executables = tuple(ToolchainExecutable.from_dict(item) for item in payload.get("executables", ()))
        roots = tuple(ToolchainRoot.from_dict(item) for item in payload.get("roots", ()))
        path = tuple(Path(str(item)) for item in payload.get("path", ()))
        # schema_version 与 manifest_hash 是失败关闭契约的一部分，不能从
        # 当前常量或内容重新推导；缺失/空值时直接拒绝持久化事实。
        schema_version = payload["schema_version"]
        if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
            raise ValueError(f"schema_version 必须是整数 {SCHEMA_VERSION}")
        manifest_hash = _sha256(str(payload["manifest_hash"]), "manifest_hash")
        return cls(
            grant_id=str(payload["grant_id"]),
            created_at=str(payload["created_at"]),
            toolchain_version=str(payload["toolchain_version"]),
            declared={str(key): str(value) for key, value in dict(payload.get("declared") or {}).items()},
            executables=executables,
            roots=roots,
            path=path,
            env={str(key): str(value) for key, value in dict(payload.get("env") or {}).items()},
            schema_version=schema_version,
            manifest_hash=manifest_hash,
        )


def _validate_manifest_facts(
    executables: tuple[ToolchainExecutable, ...],
    roots: tuple[ToolchainRoot, ...],
    path: tuple[Path, ...],
    declared: Mapping[str, str],
    env: Mapping[str, str],
) -> None:
    names = [item.name for item in executables]
    if len(names) != len(set(names)):
        raise ValueError("executable name 不能重复")
    if set(names) != set(declared):
        raise ValueError("declared 必须与 executable 集合一致")
    root_pairs = [(item.host_realpath, item.mount_path) for item in roots]
    if len(root_pairs) != len(set(root_pairs)):
        raise ValueError("toolchain root 不能重复")
    if len(path) != len(set(path)):
        raise ValueError("path 不能重复")
    for name, version in declared.items():
        if name not in names:
            raise ValueError("declared 包含未声明的 executable")
        _non_empty(version, "declared version")
    for item in executables:
        if not any(
            item.host_realpath.is_relative_to(root.host_realpath) and item.mount_path.is_relative_to(root.mount_path)
            for root in roots
        ):
            raise ValueError(f"executable {item.name} 必须位于声明的 root 内")
        if item.mount_path.parent not in path:
            raise ValueError(f"executable {item.name} 的 mount 目录必须出现在 path 中")
    for item in path:
        if not any(item.is_relative_to(root.mount_path) for root in roots):
            raise ValueError("path 越出 toolchain roots")
    for name, value in env.items():
        upper = name.upper()
        if (
            _SENSITIVE_ENV_NAMES.intersection({upper})
            or upper.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
            or upper.startswith(("AWS_", "AZURE_", "GOOGLE_CLOUD_"))
        ):
            raise ValueError(f"env 不能包含敏感变量: {name}")
        if not isinstance(value, str):
            raise ValueError("env value 必须是字符串")
