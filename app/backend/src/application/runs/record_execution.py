"""Host 执行用例：在既有 Run/Attempt 上记录工具调用、执行生命周期和受管产物。"""

from __future__ import annotations

import asyncio
import re
from dataclasses import asdict, replace
from typing import Any

from application.runs.execution import ExecutionBackend
from application.runs.journal import EventJournal
from domain.execution import ExecutionRequest, ProcessResult


def _exit_summary(result: ProcessResult) -> dict:
    return {
        "exit_code": result.exit_code,
        "duration_ms": int(result.duration_seconds * 1000),
        "timed_out": result.timed_out,
        "cancelled": result.cancelled,
        "unknown_side_effects": result.unknown_side_effects,
        "output_limit_reached": result.output_limit_reached,
        "output_truncated": result.output_truncated,
        "artifact_ids": [s.artifact_id for s in (result.stdout_spool, result.stderr_spool) if s and s.artifact_id],
    }


async def execute_tool(request: ExecutionRequest, *, backend: ExecutionBackend, journal: EventJournal) -> dict:
    """仅供已准入的 Host 调用；不注册 Shell 工具，不向模型返回原始输出或路径。"""
    run = journal.store.run_for_execution(request)
    correlation = {"execution_id": request.execution_id, "tool_call_id": request.tool_call_id}

    async def emit(kind: str, **payload: Any) -> None:
        await journal.emit(run, kind, {**correlation, **payload}, attempt_id=request.attempt_id)

    await emit(
        "tool.started",
        name="shell",
        sandbox=request.policy.mode,
        command_summary="shell" if isinstance(request.command, str) else "argv",
        cwd="working_root" if request.cwd == str(request.scope.working_root) else "subdirectory",
    )
    try:
        handle = await backend.start(request)
    except (Exception, asyncio.CancelledError) as exc:
        failure = {"error": "execution_start_failed", "artifact_ids": [], "unknown_side_effects": True}
        await emit("tool.failed", name="shell", **failure)
        if isinstance(exc, asyncio.CancelledError):
            raise
        return failure

    errors: set[str] = set()
    started = False
    terminal = None
    sequence = 0

    async def consume_events() -> None:
        nonlocal started, terminal, sequence
        async for event in handle.events():
            if (
                event.execution_id != request.execution_id
                or event.tool_call_id != request.tool_call_id
                or type(event.sequence) is not int
                or event.sequence <= sequence
                or terminal is not None
                or (event.type == "started") == started
            ):
                raise ValueError("执行事件关联或顺序不匹配")
            sequence = event.sequence
            if event.type == "started":
                identity = asdict(event.identity) if event.identity else None
                if identity:
                    del identity["execution_id"]
                await emit("execution.started", identity=identity)
                started = True
            elif event.type in ("stdout", "stderr") and event.data:
                await emit(f"execution.{event.type}", sequence=event.sequence, data=event.data)
            elif event.type == "failed":
                if re.fullmatch(r"spool_(no_space|io_error|cleanup_failed|incomplete):(stdout|stderr)", event.data):
                    errors.add(event.data)
                else:
                    errors.add("execution_backend_failed")
            elif event.type == "exited":
                terminal = event

    failure_code = None
    cancellation = None
    # cancel() 结算时才发布磁盘错误和 exited。外层取消不应关闭唯一事件迭代器。
    consumer = asyncio.create_task(consume_events())
    try:
        await asyncio.shield(consumer)
        result = await handle.wait()
        if terminal is None or (terminal.exit_code, terminal.timed_out, terminal.cancelled) != (
            result.exit_code,
            result.timed_out,
            result.cancelled,
        ):
            raise ValueError("执行终态与结算结果不匹配")
    except (Exception, asyncio.CancelledError) as exc:
        cancellation = exc if isinstance(exc, asyncio.CancelledError) else None
        failure_code = "execution_cancelled" if cancellation else "execution_stream_failed"
        try:
            result = await handle.cancel(grace_seconds=0.1)
        except Exception:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            failure = {"error": "execution_unsettled", "artifact_ids": [], "unknown_side_effects": True}
            await emit("tool.failed", name="shell", **failure)
            if cancellation:
                raise cancellation from None
            return failure
        if cancellation:
            # 读取器自身被取消时，已关闭的异步生成器不能续读；从同一 handle 的队列接续原序号。
            if consumer.cancelled():
                consumer = asyncio.create_task(consume_events())
            try:
                # 正常后端在 cancel 返回前已入队结束标志；异常后端不能阻塞 Host 关闭。
                await asyncio.wait_for(consumer, timeout=1)
            except (Exception, asyncio.CancelledError):
                errors.add("execution_backend_failed")
                result = replace(result, stdout_spool=None, stderr_spool=None, unknown_side_effects=True)
        else:
            # 不信任关联错误的输出，不能将其归到这个 Attempt。
            result = replace(result, stdout_spool=None, stderr_spool=None, unknown_side_effects=True)

    try:
        journal.store.save_execution_spools(request, result)
    except Exception:
        # 文件写入不等于 Host 登记成功；拒绝暴露未登记 ID，孤立文件留给生命周期编排处理。
        result = replace(
            result,
            stdout_spool=replace(result.stdout_spool, artifact_id=None) if result.stdout_spool else None,
            stderr_spool=replace(result.stderr_spool, artifact_id=None) if result.stderr_spool else None,
        )
        failure_code = "execution_artifact_failed"
    summary = _exit_summary(result)
    if started:
        await emit("execution.exited", **summary)
    summary["sandbox"] = request.policy.mode
    summary["preview_bytes"] = {
        "stdout": len(result.stdout_preview.encode()),
        "stderr": len(result.stderr_preview.encode()),
    }
    summary["streams"] = [asdict(s) for s in (result.stdout_spool, result.stderr_spool) if s]
    if failure_code:
        summary["error"] = failure_code
    if errors:
        summary["spool_errors"] = sorted(errors)
    failed = result.exit_code != 0 or result.unknown_side_effects or bool(errors) or bool(failure_code)
    await emit("tool.failed" if failed else "tool.completed", name="shell", **summary)
    if cancellation:
        raise cancellation
    return summary
