"""Host 侧 Workspace backend，隔离 Octop 私有路径与用户文件工具。"""

from __future__ import annotations

from pathlib import Path

from deepagents.backends.filesystem import FilesystemBackend
from deepagents.backends.protocol import FileDownloadResponse, LsResult

_CONTEXT_FILES = frozenset({"AGENTS.md", "SOUL.md", "MEMORY.md", "USER.md"})


class RuntimeWorkspaceBackend(FilesystemBackend):
    """私有 Skills 不扫描；仅指定 Agent Home 上下文文件由 Host 只读提供。"""

    # 文件工具运行在虚拟根；不要让模型看到宿主 Agent Home 绝对路径，
    # 否则绝对路径会被 virtual root 重新拼进用户 Workspace。
    sandbox_workspace_dir = "/"

    def __init__(self, *, agent_home: str | Path, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agent_home = Path(agent_home).resolve()

    def _context_file(self, path: str) -> Path | None:
        candidate = Path(path)
        if not candidate.is_absolute() or candidate.name not in _CONTEXT_FILES:
            return None
        resolved = candidate.resolve()
        return resolved if resolved.parent == self.agent_home else None

    def ls(self, path: str) -> LsResult:
        normalized = path.replace("\\", "/")
        if normalized.endswith("/.octop") or "/.octop/" in normalized:
            return LsResult(entries=[])
        return super().ls(path)

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        responses = []
        for path in paths:
            context = self._context_file(path)
            if context is None:
                responses.extend(super().download_files([path]))
                continue
            content = context.read_bytes() if context.is_file() else b""
            responses.append(FileDownloadResponse(path=path, content=content))
        return responses
