from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import AsyncExitStack, asynccontextmanager


@asynccontextmanager
async def locked_many(locks: dict[str, asyncio.Lock], lock_ids: Iterable[str]) -> AsyncIterator[None]:
    """按 ID 排序逐把获取锁；任意一步取消时 AsyncExitStack 释放已取得的锁。"""
    ordered = [locks.setdefault(lock_id, asyncio.Lock()) for lock_id in sorted(set(lock_ids))]
    async with AsyncExitStack() as stack:
        for lock in ordered:
            await stack.enter_async_context(lock)
        yield
