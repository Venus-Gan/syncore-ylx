"""同一轮主流和继承其上下文的子任务共享停止信号。"""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar


class CallScope:
    def __init__(self, previous: "CallScope | None" = None):
        # HITL 继续时旧上下文仍禁止新调用，同一 Attempt 共用在途登记。
        self.stopping = False
        self.closing_stream = False
        self.cleanup_failed = False
        self._active = previous._active if previous else {}
        self._idle = previous._idle if previous else asyncio.Event()
        if not self._active:
            self._idle.set()

    @contextmanager
    def track(self):
        if self.stopping:
            raise asyncio.CancelledError
        # 同一 Task 可能嵌套调用模型和工具，逐次登记。
        token = object()
        self._active[token] = asyncio.current_task()
        self._idle.clear()
        try:
            yield
        finally:
            del self._active[token]
            if not self._active:
                self._idle.set()

    async def drain(self, grace: float) -> None:
        self.stopping = True
        if self._idle.is_set():
            return
        try:
            await asyncio.wait_for(self._idle.wait(), grace)
        except TimeoutError:
            # 强行取消在途调用只能证明任务退出，不能证明调用结果。
            self.cleanup_failed = True
            for task in set(self._active.values()):
                task.cancel()
            await self._idle.wait()


call_scope: ContextVar[CallScope | None] = ContextVar("call_scope", default=None)


def check_call_allowed() -> None:
    """等待准入、审批或基线落定后，在实际调用前复查。"""
    scope = call_scope.get()
    if scope is not None and scope.stopping:
        raise asyncio.CancelledError


@contextmanager
def track_call():
    scope = call_scope.get()
    if scope is None:
        yield
    else:
        with scope.track():
            yield
