"""Run 用例拥有的执行 port；实现位于 execution/，不得在此复制 adapter。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from domain.execution import ExecutionRequest, ProcessEvent, ProcessResult


@runtime_checkable
class ExecutionHandle(Protocol):
    """单个执行的生命周期；事件流与结算必须可重复读取同一结果。"""

    def events(self) -> AsyncIterator[ProcessEvent]:
        """按序返回直到终态事件为止的有界事件流。"""
        ...

    async def wait(self) -> ProcessResult:
        """等待并返回唯一结算结果；重复调用返回同一结果。"""
        ...

    async def cancel(self, *, grace_seconds: float) -> ProcessResult:
        """请求取消并完成结算；已完成时保持原结果。"""
        ...


@runtime_checkable
class ExecutionBackend(Protocol):
    """启动一个执行并返回其 handle；不得读取 Conversation 或 Host records。"""

    async def start(self, request: ExecutionRequest) -> ExecutionHandle: ...

    async def close(self, *, grace_seconds: float = 0.1) -> None:
        """结算全部活动执行；重复调用安全，关闭后拒绝新执行。"""
        ...
