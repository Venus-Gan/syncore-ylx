from __future__ import annotations

from application.artifacts.ports import ArtifactBytes, ArtifactRead, ArtifactResolver
from application.views import ArtifactDownload


class ArtifactDownloads:
    """按 ID 和会话读取产物，保留普通产物的旧下载入口。"""

    def __init__(self, resolver: ArtifactResolver):
        self.resolver = resolver

    def download(self, artifact_id: str, options: ArtifactRead | None = None) -> ArtifactDownload | ArtifactBytes:
        if options is None:
            return self.resolver.resolve(artifact_id)
        return self.resolver.resolve(artifact_id, options)
