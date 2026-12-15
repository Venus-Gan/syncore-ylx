from __future__ import annotations

import asyncio
import contextlib
import contextvars
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from errors import WorkbenchError

T = TypeVar("T")


async def wait_for_settled(future: asyncio.Future[Any]) -> None:
    """等待已受遮蔽的 worker future 落定；期间再次取消不打断等待。"""
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError:
            continue
        except Exception:
            break
    if not future.cancelled():
        future.exception()


async def run_sqlite_write[T](worker: SQLiteWriteWorker | None, operation: Callable[[], T]) -> T:
    """在注入 worker 时走有界线程池；未注入的测试兼容路径直接执行同步单元。"""
    if worker is None:
        return operation()
    return await worker.run(operation)


class SQLiteWriteWorker:
    """有界 SQLite 写 worker：同步事务单元整体在线程内执行，不阻塞事件循环。

    每个同步单元自行创建 Session、检查、写入并在结束时 commit/rollback 与 close；
    worker 只负责线程与准入。调用方取消不会撤销已启动的线程事务：等待其落定后
    才释放准入，再向调用方传播 CancelledError。"""

    def __init__(self, *, max_workers: int = 1, max_pending: int = 64):
        if max_workers < 1:
            raise ValueError("max_workers 必须大于 0")
        if max_pending < max_workers:
            raise ValueError("max_pending 不能小于 max_workers")
        self.max_workers = max_workers
        self.max_pending = max_pending
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="syncore-sqlite-write")
        self._pending: set[asyncio.Future[Any]] = set()
        self._closed = False

    @property
    def pending_count(self) -> int:
        """尚未落定的写单元数（含排队与执行中）。"""
        return sum(1 for future in self._pending if not future.done())

    def submit(self, operation: Callable[[], T]):
        """把完整同步单元提交到有界线程池；超过首版准入容量时明确冲突。"""
        if self._closed:
            raise WorkbenchError("sqlite_write_worker_closed", "SQLite 写 worker 已关闭", 503)
        if self.pending_count >= self.max_pending:
            raise WorkbenchError("sqlite_write_worker_busy", "SQLite 写 worker 已满，请稍后重试", 503)
        loop = asyncio.get_running_loop()
        context = contextvars.copy_context()
        future = loop.run_in_executor(self._executor, context.run, operation)
        self._pending.add(future)
        future.add_done_callback(self._pending.discard)
        return future

    async def run(self, operation: Callable[[], T]) -> T:
        """运行一个完整同步单元；调用方取消也要等已启动事务落定后再传播。"""
        future = self.submit(operation)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # 线程无法被取消。等待 commit/rollback 完成才让 finally 释放准入，
            # 绝不能把 await 的 CancelledError 当作事务已回滚或允许重入。
            await wait_for_settled(future)
            with contextlib.suppress(BaseException):
                future.result()
            raise

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await asyncio.to_thread(self._executor.shutdown, wait=True)
