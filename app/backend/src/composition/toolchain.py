"""显式 Host ToolchainGrant resolver。

组合层是唯一同时可见 application port 与 execution doctor 的位置。resolver
只读取 Settings 指定的 Host manifest；模型、请求和 API 都不能提供路径或 hash。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from application.runs.ports import ToolchainGrantResolver
from config import Settings
from domain.toolchain import COMMAND_MOUNT, SYSTEM_BIN_DIRS, ToolchainGrant, ToolchainUnavailable
from execution.toolchain import ToolchainDeclaration, ToolchainDoctor


class NoToolchainGrantResolver:
    """未配置 Host manifest 时不提供 grant，生产请求保持 Shell 关闭。"""

    def resolve(
        self,
        *,
        working_root: Path,
        readable_roots: Sequence[Path],
        writable_roots: Sequence[Path],
    ) -> ToolchainGrant | None:
        return None


class ExplicitToolchainGrantResolver:
    """从显式 Host manifest 解析声明，再交给受控 doctor 冻结。"""

    def __init__(self, manifest_path: Path, *, doctor: ToolchainDoctor | None = None):
        # 不对配置做 HOME 展开：manifest 只能由 Host 配置提供字面绝对路径。
        path = Path(manifest_path)
        if not path.is_absolute():
            raise ToolchainUnavailable("Toolchain manifest 必须是绝对路径")
        current = Path(path.anchor)
        for part in path.parts[1:]:
            current = current / part
            if current.is_symlink():
                raise ToolchainUnavailable("Toolchain manifest 不能穿过 symlink")
        self._path = path
        self._doctor = doctor or ToolchainDoctor()

    def resolve(
        self,
        *,
        working_root: Path,
        readable_roots: Sequence[Path],
        writable_roots: Sequence[Path],
    ) -> ToolchainGrant | None:
        try:
            payload: Any = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ToolchainUnavailable("Toolchain manifest 无法读取") from exc
        if not isinstance(payload, dict):
            raise ToolchainUnavailable("Toolchain manifest 必须是 JSON object")
        try:
            declaration = ToolchainDeclaration.from_dict(payload)
            # 旧 manifest 可能只列出 /usr/bin/git。把该文件映射成独立命令，
            # 不能把未声明的同目录命令一并放入 PATH。
            declaration = replace(
                declaration,
                requirements=tuple(
                    replace(item, mount_path=COMMAND_MOUNT / item.name, root_mount_path=COMMAND_MOUNT)
                    if item.mount_path.parent in SYSTEM_BIN_DIRS
                    else item
                    for item in declaration.requirements
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ToolchainUnavailable("Toolchain manifest 声明无效") from exc
        workspace_roots = tuple(dict.fromkeys((Path(working_root), *(Path(item) for item in readable_roots))))
        return self._doctor.doctor(
            declaration,
            workspace_roots=workspace_roots,
            writable_roots=tuple(Path(item) for item in writable_roots),
        )


def build_toolchain_resolver(settings: Settings) -> ToolchainGrantResolver:
    if settings.toolchain_manifest is None:
        return NoToolchainGrantResolver()
    return ExplicitToolchainGrantResolver(settings.toolchain_manifest)
