from __future__ import annotations

import os
from dataclasses import dataclass
from typing import BinaryIO, Protocol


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


@dataclass(frozen=True, slots=True)
class ArtifactFile:
    file: BinaryIO
    info: os.stat_result
    content_type: str
    filename: str


class ArtifactResolver(Protocol):
    """普通产物返回已核对的打开文件；受管输出只返回已验证的字节。"""

    def resolve(self, artifact_id: str, options: ArtifactRead | None = None) -> ArtifactFile | ArtifactBytes: ...
