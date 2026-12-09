"""有界、确定性的 FakeExecutionBackend，用于 H1 契约测试。

它不是 Host 进程实现：不调用宿主进程 API，也不读取真实环境；真实沙箱 adapter
在 H3 通过同一执行契约测试。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic

from application.runs.execution import ExecutionHandle
from domain.execution import ExecutionRequest, ProcessEvent, ProcessResult

_DEFAULT_OUTPUT_LIMIT_BYTES = 64 * 1024
_TRUNCATION_MARKER = b"...[truncated]..."


def _bounded_preview(text: str, limit_bytes: int) -> tuple[str, bool]:
    """返回不超过 limit_bytes 的 UTF-8 预览；截断时保留 head/tail。"""
    raw = text.encode("utf-8")
    if len(raw) <= limit_bytes:
        return text, False
    if limit_bytes <= len(_TRUNCATION_MARKER):
        return raw[:limit_bytes].decode("utf-8", errors="ignore"), True
    available = limit_bytes - len(_TRUNCATION_MARKER)
    head = available // 2
    tail = available - head
    bounded = raw[:head] + _TRUNCATION_MARKER + (raw[-tail:] if tail else b"")
    return bounded.decode("utf-8", errors="ignore"), True


class _ExecutionCancelled(Exception):
    """协作取消信号；与 task.cancel 的强制回收区分。"""


@dataclass(frozen=True, slots=True)
class FakeExecutionScenario:
    """一次 Fake 执行的可控输入；只表达契约测试需要的观察结果。"""

    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    delay_seconds: float = 0.0
    reports_unknown_side_effects: bool = False
    ignores_cancel: bool = False
    spool_artifact: str | None = None


class _FakeExecutionHandle:
    def __init__(
        self,
        request: ExecutionRequest,
        scenario: FakeExecutionScenario,
        on_settled: Callable[[], None],
    ) -> None:
        self._request = request
        self._scenario = scenario
        self._on_settled = on_settled
        self._events: asyncio.Queue[ProcessEvent | None] = asyncio.Queue()
        self._done: asyncio.Future[ProcessResult] = asyncio.get_running_loop().create_future()
        self._result: ProcessResult | None = None
        self._sequence = 0
        self._started_at = monotonic()
        self._output_preview = ""
        self._output_truncated = False
        self._cancel_requested = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._force_cancelled = False

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        try:
            await self._run_script()
        except asyncio.CancelledError:
            self._settle_cancelled(forced=self._force_cancelled)
            raise

    async def _run_script(self) -> None:
        self._emit(ProcessEvent.started(sequence=self._next_sequence()))
        limit_bytes = self._output_limit_bytes()
        stdout_preview, stdout_truncated = _bounded_preview(self._scenario.stdout, limit_bytes)
        stderr_preview, stderr_truncated = _bounded_preview(self._scenario.stderr, limit_bytes)
        if self._scenario.stdout:
            self._emit(ProcessEvent.stdout(sequence=self._next_sequence(), data=stdout_preview))
            if stdout_truncated:
                self._emit(ProcessEvent.truncated(sequence=self._next_sequence(), data="stdout"))
        if self._scenario.stderr:
            self._emit(ProcessEvent.stderr(sequence=self._next_sequence(), data=stderr_preview))
            if stderr_truncated:
                self._emit(ProcessEvent.truncated(sequence=self._next_sequence(), data="stderr"))
        if self._scenario.spool_artifact is not None:
            self._emit(
                ProcessEvent.artifact(
                    sequence=self._next_sequence(),
                    artifact_id=self._scenario.spool_artifact,
                )
            )
        preview_parts = [part for part in (stdout_preview, stderr_preview) if part]
        output_preview, combined_truncated = _bounded_preview("\n".join(preview_parts), limit_bytes)
        output_truncated = stdout_truncated or stderr_truncated or combined_truncated
        self._output_preview = output_preview
        self._output_truncated = output_truncated
        try:
            await self._wait_before_exit()
        except TimeoutError:
            self._settle(
                ProcessResult(
                    exit_code=None,
                    duration_seconds=max(0.0, monotonic() - self._started_at),
                    timed_out=True,
                    output_preview=output_preview,
                    spool_artifact=self._scenario.spool_artifact,
                    unknown_side_effects=self._scenario.reports_unknown_side_effects,
                    output_truncated=output_truncated,
                )
            )
            return
        except _ExecutionCancelled:
            self._settle_cancelled()
            return
        self._settle(
            ProcessResult(
                exit_code=self._scenario.exit_code,
                duration_seconds=max(0.0, monotonic() - self._started_at),
                output_preview=output_preview,
                spool_artifact=self._scenario.spool_artifact,
                output_truncated=output_truncated,
            )
        )

    def _output_limit_bytes(self) -> int:
        policy_limit = self._request.scope.policy.limits.output_bytes
        if policy_limit is None:
            return _DEFAULT_OUTPUT_LIMIT_BYTES
        return max(1, min(policy_limit, _DEFAULT_OUTPUT_LIMIT_BYTES))

    async def _wait_before_exit(self) -> None:
        delay = max(0.0, self._scenario.delay_seconds)
        wall_seconds = self._request.scope.policy.limits.wall_seconds
        timeout = None
        if wall_seconds is not None:
            timeout = wall_seconds - (monotonic() - self._started_at)
            if timeout <= 0:
                raise TimeoutError

        delay_task = asyncio.create_task(asyncio.sleep(delay))
        if self._scenario.ignores_cancel:
            try:
                await asyncio.wait_for(asyncio.shield(delay_task), timeout)
            except TimeoutError:
                delay_task.cancel()
                with suppress(asyncio.CancelledError):
                    await delay_task
                raise
            return

        cancel_task = asyncio.create_task(self._cancel_requested.wait())
        try:
            done, _ = await asyncio.wait(
                {delay_task, cancel_task},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done:
                raise _ExecutionCancelled
            if delay_task in done:
                return
            raise TimeoutError
        finally:
            for task in (delay_task, cancel_task):
                task.cancel()
            await asyncio.gather(delay_task, cancel_task, return_exceptions=True)

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def _emit(self, event: ProcessEvent) -> None:
        self._events.put_nowait(event)

    def _settle(self, result: ProcessResult) -> None:
        if self._result is not None:
            return
        self._result = result
        self._emit(
            ProcessEvent.exited(
                sequence=self._next_sequence(),
                exit_code=result.exit_code,
                timed_out=result.timed_out,
                cancelled=result.cancelled,
            )
        )
        self._events.put_nowait(None)
        if not self._done.done():
            self._done.set_result(result)
        self._on_settled()

    async def events(self) -> AsyncIterator[ProcessEvent]:
        while True:
            event = await self._events.get()
            if event is None:
                return
            yield event

    def _settle_cancelled(self, *, forced: bool = False) -> None:
        self._settle(
            ProcessResult(
                exit_code=None,
                duration_seconds=max(0.0, monotonic() - self._started_at),
                cancelled=True,
                output_preview=self._output_preview,
                spool_artifact=self._scenario.spool_artifact,
                # 宽限期后强制 task.cancel 无法确认进程是否已产生副作用；协作取消
                # 仍沿用 scenario 的可控语义，避免把所有正常取消都误报为 unknown。
                unknown_side_effects=True if forced else self._scenario.reports_unknown_side_effects,
                output_truncated=self._output_truncated,
            )
        )

    async def wait(self) -> ProcessResult:
        return await asyncio.shield(self._done)

    async def cancel(self, *, grace_seconds: float) -> ProcessResult:
        if self._result is not None:
            return self._result
        self._cancel_requested.set()
        task = self._task
        if task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=max(0.0, grace_seconds))
            except TimeoutError:
                self._force_cancelled = True
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        if self._result is None:
            self._settle_cancelled()
        return await self.wait()


class FakeExecutionBackend:
    """按 scenario 运行的单机 Fake；每个 handle 独立结算。"""

    def __init__(self, scenario: FakeExecutionScenario | None = None) -> None:
        self._scenario = scenario or FakeExecutionScenario()
        self._active: set[_FakeExecutionHandle] = set()

    async def start(self, request: ExecutionRequest) -> ExecutionHandle:
        handle = _FakeExecutionHandle(request, self._scenario, lambda: self._active.discard(handle))
        self._active.add(handle)
        handle.start()
        return handle

    @property
    def active_execution_count(self) -> int:
        return len(self._active)
