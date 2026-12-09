from __future__ import annotations

from application.artifacts.ports import ArtifactResolver
from application.views import ArtifactDownload


class ArtifactDownloads:
    """Artifact 下载用例；传输层只负责 FileResponse。"""

    def __init__(self, resolver: ArtifactResolver):
        self.resolver = resolver

    def download(self, artifact_id: str) -> ArtifactDownload:
        return self.resolver.resolve(artifact_id)
