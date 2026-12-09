from __future__ import annotations

from pathlib import Path


class OctopPrivateAccess:
    """封装 Octop 1.0.14 私有文件捕获属性，升级时只重证此 adapter。"""

    @staticmethod
    def bind_file_capture(agent, workspace_dir: str | Path) -> None:
        """让文件捕获使用 Workspace 根，同时保留 agent 的 checkpoint/memory 目录。"""
        capture = getattr(agent, "_file_capture", None)
        if capture is None or not hasattr(capture, "_workspace"):
            return
        from octop_harness.backends.workspace import BackendWorkspace

        capture._workspace = BackendWorkspace(
            agent.backend,
            str(workspace_dir),
            system_files_path=".octop",
        )
