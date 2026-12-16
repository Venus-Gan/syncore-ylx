"""同一轮主流和继承其上下文的子任务共享停止信号。"""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar


class CallScope:
    def __init__(self):
        self.stopping = False
        self._active = {}
        self._idle = asyncio.Event()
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
