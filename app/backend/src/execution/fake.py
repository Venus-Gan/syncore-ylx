"""有界、确定性的 FakeExecutionBackend，用于执行契约测试。

它不是 Host 进程实现：不调用宿主进程 API，也不读取真实环境；真实沙箱 adapter
通过同一执行契约测试。
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from time import monotonic
from typing import Literal

from application.runs.execution import ExecutionHandle
from domain.execution import (
    ExecutionRequest,
    OutputPolicy,
    ProcessEvent,
    ProcessResult,
    SpoolMetadata,
)

_DEFAULT_OUTPUT_LIMIT_BYTES = 64 * 1024
_TRUNCATION_MARKER = b"...[truncated]..."


def _bounded_preview(raw: bytes, limit_bytes: int) -> tuple[str, int]:
    """返回有界 UTF-8 head/tail 预览及未保留的原始内容字节数。

    非 UTF-8 字节只在模型文本预览中省略；spool 仍按原始 bytes 统计和哈希。
    """
    if len(raw) <= limit_bytes:
        return raw.decode("utf-8", errors="ignore"), 0
    if limit_bytes <= len(_TRUNCATION_MARKER):
        preview = raw[:limit_bytes].decode("utf-8", errors="ignore")
        return preview, len(raw) - len(preview.encode("utf-8"))
    available = limit_bytes - len(_TRUNCATION_MARKER)
    head = available // 2
    tail = available - head
    tail_bytes = raw[-tail:] if tail else b""
    head_preview = raw[:head].decode("utf-8", errors="ignore")
    tail_preview = tail_bytes.decode("utf-8", errors="ignore")
    omitted = len(raw) - len(head_preview.encode("utf-8")) - len(tail_preview.encode("utf-8"))
    return head_preview + _TRUNCATION_MARKER.decode("ascii") + tail_preview, omitted


def _raw_bytes(value: str | bytes) -> bytes:
    return value.encode("utf-8") if isinstance(value, str) else bytes(value)


def _spool(
    stream: Literal["stdout", "stderr"],
    raw: bytes,
    allowance: int,
    artifact_id: str | None,
) -> SpoolMetadata:
    stored = raw[:allowance]
    return SpoolMetadata(
        stream=stream,
        observed_bytes=len(raw),
        stored_bytes=len(stored),
        artifact_truncated=len(stored) < len(raw),
        sha256=hashlib.sha256(stored).hexdigest(),
        artifact_id=artifact_id,
    )


class _ExecutionCancelled(Exception):
    """协作取消信号；与 task.cancel 的强制回收区分。"""


@dataclass(frozen=True, slots=True)
class FakeExecutionScenario:
    """一次 Fake 执行的可控输入；只表达契约测试需要的观察结果。"""

    stdout: str | bytes = ""
    stderr: str | bytes = ""
    exit_code: int = 0
    delay_seconds: float = 0.0
    reports_unknown_side_effects: bool = False
    ignores_cancel: bool = False
    spool_artifact: str | None = None
    output_policy: OutputPolicy | None = None
    chunk_size_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.chunk_size_bytes is not None and self.chunk_size_bytes < 1:
            raise ValueError("FakeExecutionScenario.chunk_size_bytes 必须是正整数")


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
        self._stdout_preview = ""
        self._stderr_preview = ""
        self._stdout_omitted_bytes = 0
        self._stderr_omitted_bytes = 0
        self._stdout_spool: SpoolMetadata | None = None
        self._stderr_spool: SpoolMetadata | None = None
        self._output_truncated = False
        self._output_limit_reached = False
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

    def _chunks(self, raw: bytes) -> tuple[bytes, ...]:
        size = self._scenario.chunk_size_bytes
        if size is None:
            return (raw,)
        return tuple(raw[index : index + size] for index in range(0, len(raw), size))

    async def _run_script(self) -> None:
        self._emit(ProcessEvent.started(sequence=self._next_sequence()))
        policy = self._scenario.output_policy or OutputPolicy.from_legacy_limit(self._output_limit_bytes())
        stdout_raw = b"".join(self._chunks(_raw_bytes(self._scenario.stdout)))
        stderr_raw = b"".join(self._chunks(_raw_bytes(self._scenario.stderr)))
        stdout_preview, stdout_omitted = _bounded_preview(stdout_raw, policy.preview_bytes_per_stream)
        stderr_preview, stderr_omitted = _bounded_preview(stderr_raw, policy.preview_bytes_per_stream)
        stdout_allowance = min(policy.spool_bytes_per_stream, policy.spool_bytes_total_per_attempt)
        stdout_spool = _spool("stdout", stdout_raw, stdout_allowance, self._scenario.spool_artifact)
        stderr_allowance = min(
            policy.spool_bytes_per_stream,
            policy.spool_bytes_total_per_attempt - stdout_spool.stored_bytes,
        )
        stderr_spool = _spool("stderr", stderr_raw, stderr_allowance, self._scenario.spool_artifact)

        if stdout_raw:
            self._emit(ProcessEvent.stdout(sequence=self._next_sequence(), data=stdout_preview))
            if stdout_omitted or stdout_spool.artifact_truncated:
                self._emit(ProcessEvent.truncated(sequence=self._next_sequence(), data="stdout"))
        if stderr_raw:
            self._emit(ProcessEvent.stderr(sequence=self._next_sequence(), data=stderr_preview))
            if stderr_omitted or stderr_spool.artifact_truncated:
                self._emit(ProcessEvent.truncated(sequence=self._next_sequence(), data="stderr"))
        if self._scenario.spool_artifact is not None:
            self._emit(
                ProcessEvent.artifact(
                    sequence=self._next_sequence(),
                    artifact_id=self._scenario.spool_artifact,
                )
            )

        preview_parts = [part for part in (stdout_preview, stderr_preview) if part]
        output_preview, combined_omitted = _bounded_preview(
            "\n".join(preview_parts).encode("utf-8"), policy.preview_bytes_total
        )
        self._output_preview = output_preview
        self._stdout_preview = stdout_preview
        self._stderr_preview = stderr_preview
        self._stdout_omitted_bytes = stdout_omitted
        self._stderr_omitted_bytes = stderr_omitted
        self._stdout_spool = stdout_spool
        self._stderr_spool = stderr_spool
        self._output_truncated = any(
            (
                stdout_omitted > 0,
                stderr_omitted > 0,
                combined_omitted > 0,
                stdout_spool.artifact_truncated,
                stderr_spool.artifact_truncated,
            )
        )
        self._output_limit_reached = policy.on_spool_limit == "terminate" and (
            stdout_spool.artifact_truncated or stderr_spool.artifact_truncated
        )
        if self._output_limit_reached:
            self._settle(self._make_result(cancelled=True, output_limit_reached=True))
            return
        try:
            await self._wait_before_exit()
        except TimeoutError:
            self._settle(
                self._make_result(
                    timed_out=True,
                    unknown_side_effects=self._scenario.reports_unknown_side_effects,
                )
            )
            return
        except _ExecutionCancelled:
            self._settle_cancelled()
            return
        self._settle(self._make_result(exit_code=self._scenario.exit_code))

    def _output_limit_bytes(self) -> int:
        policy_limit = self._request.scope.policy.limits.output_bytes
        if policy_limit is None:
            return _DEFAULT_OUTPUT_LIMIT_BYTES
        return max(1, min(policy_limit, _DEFAULT_OUTPUT_LIMIT_BYTES))

    async def _wait_before_exit(self) -> None:
        delay = max(0.0, self._scenario.delay_seconds)
        wall_seconds = self._request.scope.policy.limits.wall_seconds
        if self._request.timeout_seconds is not None:
            wall_seconds = (
                self._request.timeout_seconds
                if wall_seconds is None
                else min(wall_seconds, self._request.timeout_seconds)
            )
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
        self._events.put_nowait(
            replace(
                event,
                execution_id=self._request.execution_id,
                tool_call_id=self._request.tool_call_id,
            )
        )

    def _make_result(
        self,
        *,
        exit_code: int | None = None,
        timed_out: bool = False,
        cancelled: bool = False,
        output_limit_reached: bool = False,
        unknown_side_effects: bool = False,
    ) -> ProcessResult:
        return ProcessResult(
            exit_code=exit_code,
            duration_seconds=max(0.0, monotonic() - self._started_at),
            timed_out=timed_out,
            cancelled=cancelled,
            output_preview=self._output_preview,
            stdout_preview=self._stdout_preview,
            stderr_preview=self._stderr_preview,
            stdout_omitted_bytes=self._stdout_omitted_bytes,
            stderr_omitted_bytes=self._stderr_omitted_bytes,
            stdout_spool=self._stdout_spool,
            stderr_spool=self._stderr_spool,
            spool_artifact=self._scenario.spool_artifact,
            unknown_side_effects=unknown_side_effects,
            output_truncated=self._output_truncated,
            output_limit_reached=output_limit_reached,
        )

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
            self._make_result(
                cancelled=True,
                output_limit_reached=self._output_limit_reached,
                unknown_side_effects=(True if forced else self._scenario.reports_unknown_side_effects),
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
        self._closed = False

    async def start(self, request: ExecutionRequest) -> ExecutionHandle:
        if self._closed:
            raise RuntimeError("ExecutionBackend is closed")
        handle = _FakeExecutionHandle(request, self._scenario, lambda: self._active.discard(handle))
        self._active.add(handle)
        handle.start()
        return handle

    async def close(self, *, grace_seconds: float = 0.1) -> None:
        self._closed = True
        await asyncio.gather(*(handle.cancel(grace_seconds=grace_seconds) for handle in tuple(self._active)))

    @property
    def active_execution_count(self) -> int:
        return len(self._active)
