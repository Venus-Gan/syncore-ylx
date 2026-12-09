from __future__ import annotations

from typing import Protocol

from application.views import ArtifactDownload


class ArtifactResolver(Protocol):
    """按 Artifact 身份完成归属、敏感路径与符号链接校验后返回可下载文件。"""

    def resolve(self, artifact_id: str) -> ArtifactDownload: ...
