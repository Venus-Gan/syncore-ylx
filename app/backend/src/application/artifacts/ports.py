from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from application.views import ArtifactDownload


@dataclass(frozen=True, slots=True)
class ArtifactRead:
    conversation_id: str | None = None
    offset: int | None = None
    limit: int | None = None

    @property
    def paged(self) -> bool:
        return self.offset is not None or self.limit is not None


@dataclass(frozen=True, slots=True)
class ArtifactBytes:
    content: bytes
    filename: str
    total_size: int


class ArtifactResolver(Protocol):
    """普通产物返回安全路径；受管输出只返回已验证的字节。"""

    def resolve(self, artifact_id: str, options: ArtifactRead | None = None) -> ArtifactDownload | ArtifactBytes: ...
