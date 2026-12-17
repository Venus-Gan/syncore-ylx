from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any, Protocol

from application.sqlite_write_worker import SQLiteWriteWorker, run_sqlite_write, wait_for_settled
from domain.execution import TERMINAL_STATUSES, ExecutionRequest, ProcessResult
from domain.execution_events import OUTPUT_EVENTS
from domain.run_attempts import CommittedApproval, CommittedTerminal
from domain.side_effect import FileRelease, SideEffectResult

DURABLE_EXCLUSIONS = {"message.delta", "message.reasoning", *OUTPUT_EVENTS}
TERMINAL_EVENT_TYPES = {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}
SUBSCRIBER_CLOSED = object()
logger = logging.getLogger("syncore.workbench.coordinator")


class JournalStore(Protocol):
    """EventJournal 所需的 durable event 能力；live buffer 不回流 Store。"""

    def get_run(self, run_id: str) -> Any: ...

    def current_attempt_id(self, run_id: str) -> str | None: ...

    def run_for_execution(self, request: ExecutionRequest) -> Any: ...

    def save_execution_spools(self, request: ExecutionRequest, result: ProcessResult) -> None: ...

    def append_event(
        self,
        run_id: str,
        event_type: str,
        payload: dict,
        durable: bool = True,
        attempt_id: str | None = None,
        *,
        allow_historical_attempt: bool = False,
        extra_append: Callable[[Any], Exception | None] | FileRelease | SideEffectResult | None = None,
    ) -> tuple[int, str, str] | None: ...

    def durable_events(self, run_id: str, after: int) -> Iterable[Any]: ...


class EventJournal:
    """持久事件、有界 live buffer 与 SSE 订阅者边界的唯一所有者。

    Store 事务是 durable event 的事实源，本类在提交后广播，
    delta/reasoning 和执行输出块只进入有界 buffer。SSE 生成器通过同一游标读取
    durable、buffer 与 live 事件，缺口生成 run.reset。
    """

    def __init__(
        self,
        store: JournalStore,
        buffer_size: int = 2048,
        heartbeat_seconds: float = 15.0,
        *,
        snapshot_provider: Callable[[str], dict],
        write_worker: SQLiteWriteWorker | None = None,
        subscriber_queue_size: int = 256,
    ):
        self.store = store
        self.buffer_size = buffer_size
        self.heartbeat_seconds = heartbeat_seconds
        self.buffers: dict[str, deque[dict]] = defaultdict(lambda: deque(maxlen=self.buffer_size))
        self.subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self.snapshot_provider = snapshot_provider
        self.write_worker = write_worker
        self.subscriber_queue_size = subscriber_queue_size
        # 同一 Run 的提交与广播必须串行，避免较早 seq 在 worker 中等待时被后一条抢先发布。
        self._emit_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        # 已开始排队、提交或发布但尚未进入 buffer 的 emit 数；这些过渡不是 seq 缺口。
        self._inflight: dict[str, int] = defaultdict(int)
        self._pending_terminals: set[tuple[str, str]] = set()

    async def emit(
        self,
        run,
        event_type: str,
        payload: dict,
        *,
        attempt_id: str | None = None,
        allow_historical_attempt: bool = False,
        extra_append: Callable[[Any], Exception | None] | FileRelease | SideEffectResult | None = None,
    ) -> dict:
        """提交 durable 事件并广播。

        extra_append 回调和 RunEvent 共享事务，异常整体回滚，拒绝时只提交拒绝状态。
        SideEffectResult 首次结算与事件一起提交。历史补证或重复结果使 Store 返回 None，
        此时返回 {}，不写入缓冲区也不广播。
        """
        run_id = run if isinstance(run, str) else run.id
        durable = event_type not in DURABLE_EXCLUSIONS

        def append() -> tuple[str | None, int, str, str] | None:
            current = self.store.current_attempt_id(run_id)
            payload_attempt_id = payload.get("attempt_id")
            resolved_attempt_id = payload_attempt_id if attempt_id is None else attempt_id
            if (
                payload_attempt_id is not None
                and resolved_attempt_id is not None
                and payload_attempt_id != resolved_attempt_id
            ):
                raise ValueError("执行事件 Attempt 与载荷不一致")
            if (
                resolved_attempt_id is not None
                and resolved_attempt_id != current
                and not allow_historical_attempt
                and not isinstance(extra_append, SideEffectResult)
            ):
                raise ValueError("执行事件不属于当前 Attempt")
            resolved_attempt_id = resolved_attempt_id if resolved_attempt_id is not None else current
            saved = self.store.append_event(
                run_id,
                event_type,
                payload,
                durable=durable,
                attempt_id=resolved_attempt_id,
                allow_historical_attempt=allow_historical_attempt,
                extra_append=extra_append,
            )
            return (resolved_attempt_id, *saved) if saved is not None else None

        def publish(outcome: tuple[str | None, int, str, str] | None) -> dict:
            if outcome is None:
                # 历史补证和重复结果都没有新事件或可广播的 seq。
                return {}
            resolved_attempt_id, seq, conversation_id, operation_id = outcome
            return self._broadcast(run_id, event_type, payload, resolved_attempt_id, seq, conversation_id, operation_id)

        if self.write_worker is None:
            async with self._emit_locks[run_id]:
                return publish(append())

        # 先计入待发布，再等待同一 Run 的串行锁；等待期间 latest_seq 可能已经可见。
        self._inflight[run_id] += 1
        try:
            async with self._emit_locks[run_id]:
                future = self.write_worker.submit(append)
                try:
                    outcome = await asyncio.shield(future)
                except asyncio.CancelledError:
                    # 已提交的序号仍是事实；取消也要等落定并保留这次提交后的发布，
                    # 否则订阅者只能等到下次心跳才发现 durable 事件。
                    await wait_for_settled(future)
                    with contextlib.suppress(Exception):
                        publish(future.result())
                    raise
                return publish(outcome)
        finally:
            self._inflight[run_id] -= 1

    @contextlib.asynccontextmanager
    async def serialize_publication(self, run_id: str, *, terminal_attempt_id: str | None = None):
        """与 emit 共用同一 Run 的提交和广播顺序。"""
        with self.pending_publication(run_id):
            async with self._emit_locks[run_id]:
                if terminal_attempt_id is None:
                    yield
                    return
                key = (run_id, terminal_attempt_id)
                self._pending_terminals.add(key)
                try:
                    yield
                finally:
                    self._pending_terminals.discard(key)

    def publish_terminal(self, event: CommittedTerminal) -> None:
        self._broadcast(
            event.run_id,
            event.event_type,
            json.loads(event.payload_json),
            event.attempt_id,
            event.seq,
            event.conversation_id,
            event.operation_id,
        )

    def publish_approval(self, approval: CommittedApproval) -> None:
        self._broadcast(
            approval.run_id,
            "approval.required",
            json.loads(approval.payload_json),
            approval.attempt_id,
            approval.seq,
            approval.conversation_id,
            approval.operation_id,
        )

    def _broadcast(self, run_id, event_type, payload, resolved_attempt_id, seq, conversation_id, operation_id) -> dict:
        event = {
            "version": "1",
            "run_id": run_id,
            "conversation_id": conversation_id,
            "operation_id": operation_id,
            "attempt_id": resolved_attempt_id,
            "seq": seq,
            "type": event_type,
            "payload": {**payload, **({"attempt_id": resolved_attempt_id} if resolved_attempt_id else {})},
        }
        # 只有序号与持久事件提交成功后，才进入 buffer 和广播。
        self.buffers[run_id].append(event)
        for queue in list(self.subscribers[run_id]):
            if not self._offer(queue, event):
                self._disconnect_subscriber(run_id, queue)
        return event

    async def save_execution_spools(self, request: ExecutionRequest, result: ProcessResult) -> None:
        """Journal 封装执行 spool 的 worker 写入，调用方不越过 journal 访问 store。"""
        await run_sqlite_write(self.write_worker, lambda: self.store.save_execution_spools(request, result))

    @contextlib.contextmanager
    def pending_publication(self, run_id: str):
        """覆盖提交到 emit 之间的等待段，保留待发布计数，避免读取方提前判缺口。"""
        self._inflight[run_id] += 1
        try:
            yield
        finally:
            self._inflight[run_id] -= 1

    @staticmethod
    def _offer(queue: asyncio.Queue, event: dict) -> bool:
        try:
            queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            return False

    def _disconnect_subscriber(self, run_id: str, queue: asyncio.Queue) -> None:
        """只断开该慢订阅者，不把 QueueFull 暴露给 Run 执行。"""
        self.subscribers[run_id].discard(queue)
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(SUBSCRIBER_CLOSED)
        logger.warning(
            "slow SSE subscriber disconnected",
            extra={"event": "sse.subscriber_disconnected", "context": {"run_id": run_id}},
        )

    @staticmethod
    def _event_dto(event) -> dict:
        return {
            "version": "1",
            "run_id": event.run_id,
            "conversation_id": event.conversation_id,
            "operation_id": event.operation_id,
            "attempt_id": getattr(event, "__dict__", {}).get("attempt_id"),
            "seq": event.seq,
            "type": event.type,
            "payload": event.payload,
        }

    def _reset_event(self, run, latest_seq: int, reason: str) -> dict:
        return {
            "version": "1",
            "run_id": run.id,
            "conversation_id": run.conversation_id,
            "operation_id": run.operation_id,
            "seq": latest_seq,
            "type": "run.reset",
            "payload": {
                "reason": reason,
                "latest_seq": latest_seq,
                "snapshot": self.snapshot_provider(run.conversation_id),
            },
        }

    async def events(self, run_id: str, after: int) -> AsyncIterator[dict]:
        """durable、buffer 与 live 共用一个游标；缺口用 run.reset 重新对齐。"""
        self.store.get_run(run_id)
        queue: asyncio.Queue = asyncio.Queue(maxsize=self.subscriber_queue_size)
        self.subscribers[run_id].add(queue)
        cursor = after
        try:
            while True:
                run = self.store.get_run(run_id)
                available: dict[int, dict] = {}
                for event in self.store.durable_events(run_id, cursor):
                    # 终态已提交时，队首领取与对账可能尚未完成。不能从 durable 读穿本次发布。
                    if event.type in TERMINAL_EVENT_TYPES and (run_id, event.attempt_id) in self._pending_terminals:
                        continue
                    if event.seq > cursor:
                        available[event.seq] = self._event_dto(event)
                for event in self.buffers[run_id]:
                    if event["seq"] > cursor:
                        available[event["seq"]] = event
                next_seq = min(available) if available else None
                latest_seq = run.seq

                if latest_seq > cursor and (next_seq is None or next_seq > cursor + 1):
                    if self._inflight.get(run.id, 0) > 0:
                        # 写事务已提交、buffer 发布尚未执行：这是短暂过渡，不是 seq 缺口。
                        # 等发布入队后从同一 cursor 继续，不能用 run.reset 跳过已提交序号。
                        next_seq = None
                    else:
                        reset = self._reset_event(run, latest_seq, "delta_gap")
                        cursor = latest_seq
                        yield reset
                        continue

                if next_seq is not None and next_seq == cursor + 1:
                    event = available[next_seq]
                    cursor = next_seq
                    yield event
                    if event["type"] in TERMINAL_EVENT_TYPES:
                        return
                    continue

                if run.status in TERMINAL_STATUSES and self._inflight.get(run.id, 0) == 0:
                    return

                try:
                    event = await asyncio.wait_for(queue.get(), timeout=self.heartbeat_seconds)
                except TimeoutError:
                    yield {"type": "heartbeat"}
                    continue
                if event is SUBSCRIBER_CLOSED:
                    return
        finally:
            self.subscribers[run_id].discard(queue)
