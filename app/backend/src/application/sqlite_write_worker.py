from __future__ import annotations

import asyncio
import contextvars
import inspect
import threading
from collections.abc import Callable
from concurrent.futures import Future as ConcurrentFuture
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from errors import WorkbenchError

T = TypeVar("T")


class SQLiteWriteSettledCancelled(asyncio.CancelledError):
    """调用方已取消，但 SQLite 写单元已成功落定；result 是已提交的返回值。

    只有写单元已完成 commit 的路径才抛这个子类。调用方据此补做提交后的
    非事务动作（启动新 Attempt、继续结算等），最后仍向上传播取消。
    """

    def __init__(self, result: Any) -> None:
        super().__init__("SQLite 写单元已落定")
        self.result = result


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


async def await_settled_task(task: asyncio.Task[Any]) -> Any:
    """等待已开始任务落定；调用方取消不打断落定，落定后仍向上传播取消。"""
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await wait_for_settled(task)
        if not task.cancelled():
            # 旧任务失败只是已落定事实，不能覆盖调用方的取消。
            task.exception()
        raise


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
        # 以底层 concurrent.future 的落定为准。asyncio.wrap_future 的包装 Future
        # 可被单独 cancel 而线程仍在执行，不能让它的 done 状态提前释放准入。
        self._pending: set[ConcurrentFuture[Any]] = set()
        self._pending_lock = threading.Lock()
        self._closed = False

    @property
    def pending_count(self) -> int:
        """尚未落定的写单元数（含排队与执行中）。"""
        with self._pending_lock:
            return len(self._pending)

    def _forget_pending(self, future: ConcurrentFuture[Any]) -> None:
        with self._pending_lock:
            self._pending.discard(future)

    def _submit(self, operation: Callable[[], T]) -> asyncio.Future[T]:
        """内部调度原语；只由 run/submit 的遮罩取消路径使用原始 Future。"""
        with self._pending_lock:
            if self._closed:
                raise WorkbenchError("sqlite_write_worker_closed", "SQLite 写 worker 已关闭", 503)
            if len(self._pending) >= self.max_pending:
                raise WorkbenchError("sqlite_write_worker_busy", "SQLite 写 worker 已满，请稍后重试", 503)
        loop = asyncio.get_running_loop()
        context = contextvars.copy_context()
        concurrent = self._executor.submit(context.run, operation)
        with self._pending_lock:
            self._pending.add(concurrent)
        concurrent.add_done_callback(self._forget_pending)
        return asyncio.wrap_future(concurrent, loop=loop)

    def submit(self, operation: Callable[[], T]) -> asyncio.Task[T]:
        """提交完整同步单元为 Task；取消沿 run 的落定与准入释放语义。"""
        with self._pending_lock:
            if self._closed:
                raise WorkbenchError("sqlite_write_worker_closed", "SQLite 写 worker 已关闭", 503)
            if len(self._pending) >= self.max_pending:
                raise WorkbenchError("sqlite_write_worker_busy", "SQLite 写 worker 已满，请稍后重试", 503)
        return asyncio.create_task(self.run(operation))

    async def run(self, operation: Callable[[], T]) -> T:
        """运行一个完整同步单元；调用方取消也要等已启动事务落定后再传播。"""
        future = self._submit(operation)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # 线程无法被取消。等待 commit/rollback 完成才让 finally 释放准入，
            # 绝不能把 await 的 CancelledError 当作事务已回滚或允许重入。
            await wait_for_settled(future)
            if not future.cancelled():
                try:
                    result = future.result()
                except BaseException:
                    pass
                else:
                    raise SQLiteWriteSettledCancelled(result) from None
            raise

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await asyncio.to_thread(self._executor.shutdown, wait=True)


async def continue_after_settled_write(operation, continuation: Callable[[Any], Any]):
    """执行一次写操作；提交落定后才取消时仍完成 continuation，再传播取消。"""

    async def continue_with(result: Any) -> None:
        pending = continuation(result)
        if inspect.isawaitable(pending):
            await await_settled_task(asyncio.ensure_future(pending))

    try:
        result = await operation
    except SQLiteWriteSettledCancelled as exc:
        await continue_with(exc.result)
        raise
    await continue_with(result)
    return result
