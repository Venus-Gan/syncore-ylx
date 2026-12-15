from __future__ import annotations

import asyncio
import contextlib
import contextvars
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from errors import WorkbenchError

T = TypeVar("T")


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
        self._pending = 0
        self._closed = False

    @property
    def pending_count(self) -> int:
        """已提交但尚未落定的写单元数（含排队与执行中）。"""
        return self._pending

    def submit(self, operation: Callable[[], T]):
        """把完整同步单元提交到有界线程池；超过首版准入容量时明确冲突。"""
        if self._closed:
            raise WorkbenchError("sqlite_write_worker_closed", "SQLite 写 worker 已关闭", 503)
        if self._pending >= self.max_pending:
            raise WorkbenchError("sqlite_write_worker_busy", "SQLite 写 worker 已满，请稍后重试", 503)
        loop = asyncio.get_running_loop()
        context = contextvars.copy_context()
        self._pending += 1
        try:
            future = loop.run_in_executor(self._executor, context.run, operation)
        except BaseException:
            self._pending -= 1
            raise
        future.add_done_callback(self._settled)
        return future

    def _settled(self, _future) -> None:
        self._pending -= 1

    async def run(self, operation: Callable[[], T]) -> T:
        """运行一个完整同步单元；调用方取消也要等已启动事务落定后再传播。"""
        future = self.submit(operation)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # 线程无法被取消。等待 commit/rollback 完成才让 finally 释放准入，
            # 绝不能把 await 的 CancelledError 当作事务已回滚或允许重入。
            with contextlib.suppress(Exception):
                await asyncio.shield(future)
            raise

    async def run_transaction(self, session_factory: Callable[[], Any], operation: Callable[[Any], T]) -> T:
        """在同一 worker 线程内创建 Session，执行检查与写入，并统一 commit/rollback/close。"""

        def execute() -> T:
            session = session_factory()
            try:
                result = operation(session)
                session.commit()
                return result
            except BaseException:
                session.rollback()
                raise
            finally:
                session.close()

        return await self.run(execute)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await asyncio.to_thread(self._executor.shutdown, wait=True)
