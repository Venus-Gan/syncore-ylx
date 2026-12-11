from __future__ import annotations

from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager
from typing import Protocol


class RuntimeLocks(Protocol):
    """按运行身份获取配置变更与 Run 准入共用的临界区。"""

    def locked_runtimes(self, runtime_ids: Iterable[str]) -> AbstractAsyncContextManager[None]: ...

    def locked_conversations(self, conversation_ids: Iterable[str]) -> AbstractAsyncContextManager[None]: ...
