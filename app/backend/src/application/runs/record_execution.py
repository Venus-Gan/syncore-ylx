"""Host 执行用例：在既有 Run/Attempt 上记录工具调用、执行生命周期和受管产物。"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import Any

from application.runs.call_scope import check_call_allowed
from application.runs.execution import ExecutionBackend
from application.runs.journal import EventJournal
from domain.execution import PREVIEW_TRUNCATION_MARKER, ExecutionRequest, ProcessResult
from domain.shell import display_command, shell_command_summary
from domain.side_effect import SideEffectResult

_DURABLE_PREVIEW_BYTES = 512
_SENSITIVE_OUTPUT = re.compile(
    r"(?i)secret|token|password|passwd|api[-_]?key|access[-_]?key|credential|private|authorization|cookie|session|"
    r"bearer\s|sk-|gh[pousr]_|github_pat_|AKIA[A-Z0-9]{16}|[\\/]|[\x00-\x08\x0b-\x1f\x7f]"
)


def started_payload(request: ExecutionRequest) -> dict:
    command = request.command if isinstance(request.command, str) else " ".join(request.command)
    return {
        "execution_id": request.execution_id,
        "tool_call_id": request.tool_call_id,
        "name": "shell",
        "sandbox": request.policy.mode,
        "command_summary": "shell" if isinstance(request.command, str) else "argv",
        "command_display": shell_command_summary(command, request.scope),
        "cwd": "working_root" if request.cwd == str(request.scope.working_root) else "subdirectory",
        "preview_bytes": {"stdout": 0, "stderr": 0},
        "preview": _durable_preview(),
    }


def _durable_stream(text: str, omitted: int) -> tuple[str, bool]:
    # 被省略部分可能包含敏感值的键名或路径前缀，不能直接公布孤立的尾部。
    if omitted:
        text, marker, _ = text.partition(PREVIEW_TRUNCATION_MARKER)
        if not marker:
            return "[redacted]", True
    if "-----BEGIN" in text:
        return "[redacted]", bool(omitted)
    # 先按行脱敏再截取，处理带引号的 JSON、认证头、路径和二进制控制符。
    lines = []
    size = 0
    for line in text.splitlines(keepends=True):
        if _SENSITIVE_OUTPUT.search(line) or display_command(line, truncate=False) != line:
            line = "[redacted]" + ("\n" if line.endswith("\n") else "")
        raw = line.encode()
        if size + len(raw) > _DURABLE_PREVIEW_BYTES:
            lines.append(raw[: _DURABLE_PREVIEW_BYTES - size].decode(errors="ignore"))
            return "".join(lines), True
        lines.append(line)
        size += len(raw)
    return "".join(lines), bool(omitted)


def _durable_preview(result: ProcessResult | None = None) -> dict:
    if result is None:
        return {"stdout": "", "stderr": "", "truncated": False}
    stdout, out_cut = _durable_stream(result.stdout_preview, result.stdout_omitted_bytes)
    stderr, err_cut = _durable_stream(result.stderr_preview, result.stderr_omitted_bytes)
    return {"stdout": stdout, "stderr": stderr, "truncated": out_cut or err_cut}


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


@dataclass(frozen=True, slots=True)
class RecordedRelease:
    """已在放行事务中提交的 Shell 事实：启动占位与账本行不再重复登记。"""

    finish: Callable[[dict], SideEffectResult]


async def execute_tool(
    request: ExecutionRequest,
    *,
    backend: ExecutionBackend,
    journal: EventJournal,
    include_preview: bool = False,
    release: RecordedRelease | None = None,
) -> dict:
    """仅供已准入的 Host 调用；不注册 Shell 工具，不向模型返回原始输出或路径。

    release 存在时 tool.started 与副作用 started 已由同一放行事务提交，
    本函数只负责真实进程、结果证据与终态落定。
    """
    if release is None:
        journal.store.run_for_execution(request)
    correlation = {"execution_id": request.execution_id, "tool_call_id": request.tool_call_id}

    async def emit(kind: str, *, extra=None, **payload: Any) -> None:
        if kind in {"tool.started", "tool.completed", "tool.failed"}:
            payload.setdefault("preview_bytes", {"stdout": 0, "stderr": 0})
            payload.setdefault("preview", _durable_preview())
        await journal.emit(
            request.run_id,
            kind,
            {**correlation, **payload},
            attempt_id=request.attempt_id,
            extra_append=extra,
        )

    if release is None:
        await emit("tool.started", **started_payload(request))

    def _finish(summary: dict):
        return release.finish(summary) if release else None

    check_call_allowed()
    try:
        handle = await backend.start(request)
    except (Exception, asyncio.CancelledError) as exc:
        failure = {"error": "execution_start_failed", "artifact_ids": [], "unknown_side_effects": True}
        await emit("tool.failed", name="shell", extra=_finish(failure), **failure)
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

    async def settle(result: ProcessResult | None, failure_code: str | None) -> dict:
        if result is None:
            try:
                result = await handle.cancel(grace_seconds=0.1)
            except Exception:
                consumer.cancel()
                await asyncio.gather(consumer, return_exceptions=True)
                failure = {"error": "execution_unsettled", "artifact_ids": [], "unknown_side_effects": True}
                await emit("tool.failed", name="shell", extra=_finish(failure), **failure)
                return failure
            if failure_code == "execution_cancelled":
                # 读取器自身退出后才可续读同一队列；正常取消保留原消费者和原序号。
                reader = asyncio.create_task(consume_events()) if consumer.cancelled() else consumer
                try:
                    await asyncio.wait_for(reader, timeout=1)
                except TimeoutError:
                    failure_code = "execution_drain_timeout"
                except (Exception, asyncio.CancelledError):
                    failure_code = "execution_stream_failed"

        # 无论正常完成还是取消，均须在排空之后比对终态，不能只凭 cancel() 返回值登记文件。
        if failure_code in (None, "execution_cancelled"):
            if terminal is None:
                failure_code = "execution_terminal_missing"
            elif (terminal.exit_code, terminal.timed_out, terminal.cancelled) != (
                result.exit_code,
                result.timed_out,
                result.cancelled,
            ):
                failure_code = "execution_terminal_mismatch"
            elif failure_code == "execution_cancelled" and not (
                result.cancelled or result.timed_out or result.unknown_side_effects or result.exit_code is None
            ):
                # cancel() 可能取回已正常退出的进程。调用方仍收到 CancelledError。
                failure_code = None

        registered = False
        if failure_code in (None, "execution_cancelled"):
            try:
                await journal.save_execution_spools(request, result)
                registered = True
            except Exception:
                failure_code = "execution_artifact_failed"
        else:
            result = replace(result, unknown_side_effects=True)

        # 未核实或未成功登记的文件不得发布 ID，但保留实际字节计数、截断与摘要。
        if not registered:
            result = replace(
                result,
                stdout_spool=replace(result.stdout_spool, artifact_id=None) if result.stdout_spool else None,
                stderr_spool=replace(result.stderr_spool, artifact_id=None) if result.stderr_spool else None,
            )
        exit_payload = _exit_summary(result)
        summary = dict(exit_payload)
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
        # 首次持久化退出证据时一并结算。后续工具预览写入失败也不会丢失确定结果。
        finish = _finish(summary)
        if started:
            await emit("execution.exited", extra=finish, **exit_payload)
        failed = result.exit_code != 0 or result.unknown_side_effects or bool(errors) or bool(failure_code)
        # 关联或终态不可信的输出不能作为本次调用的持久证据。
        preview = _durable_preview(
            result if failure_code in (None, "execution_cancelled", "execution_artifact_failed") else None
        )
        await emit(
            "tool.failed" if failed else "tool.completed",
            name="shell",
            extra=None if started else finish,
            preview=preview,
            **summary,
        )
        # 完整的模型预算预览仅投影给 Agent，持久事件只保留独立脱敏摘录。
        if include_preview:
            summary["stdout_preview"] = result.stdout_preview
            summary["stderr_preview"] = result.stderr_preview
        return summary

    # 外层只负责接收取消。取消后仍须收齐后端在结算时发出的磁盘故障和 exited。
    consumer = asyncio.create_task(consume_events())
    cancellation = None
    failure_code = None
    result = None
    try:
        await asyncio.shield(consumer)
        result = await handle.wait()
    except asyncio.CancelledError as exc:
        cancellation = exc
        failure_code = "execution_cancelled"
    except Exception:
        failure_code = "execution_stream_failed"

    # 始终只有一个结算任务。重复取消只打断调用方的等待，不重启结算或重置排空时限。
    settlement = asyncio.create_task(settle(result, failure_code))
    while not settlement.done():
        try:
            await asyncio.shield(settlement)
        except asyncio.CancelledError as exc:
            cancellation = exc
    summary = settlement.result()
    if cancellation:
        raise cancellation
    return summary
