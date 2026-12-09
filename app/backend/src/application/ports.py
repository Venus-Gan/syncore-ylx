from __future__ import annotations

from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager
from typing import Protocol


class ProfileLocks(Protocol):
    """按 Profile 获取配置变更与 Run 准入共用的临界区。"""

    def locked_profiles(self, profile_ids: Iterable[str]) -> AbstractAsyncContextManager[None]: ...
