"""Linux bubblewrap 执行适配器。

唯一 Host 进程入口是 bwrap 本身；命令只在 jail 内执行。本模块实现 S2 的
路径镜像与最小隔离，完整进程身份和持久 Artifact 分属后续切片。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Literal

from application.runs.execution import ExecutionHandle
from domain.execution import ExecutionRequest, OutputPolicy, ProcessEvent, ProcessResult, SpoolMetadata
from execution.fake import _bounded_preview

_LOGGER = logging.getLogger(__name__)
_DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
_READ_CHUNK_BYTES = 64 * 1024


class SandboxExecutionError(RuntimeError):
    """带稳定错误码的沙箱准入或启动失败。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class BwrapPlan:
    argv: tuple[str, ...]


def _reject_symlink_components(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise SandboxExecutionError("sandbox_unrepresentable", f"路径不能穿过 symlink: {path}")


def _parent_chain(path: Path) -> tuple[Path, ...]:
    return tuple(path.parents[index] for index in range(len(path.parents) - 2, -1, -1))


def _sensitive_name(name: str, *, directory: bool) -> bool:
    if directory:
        return name in {".octop", ".ssh", ".aws", "SecretStore"}
    return (
        name in {"credentials.json", "secrets.json", "secrets.json.bak", "providers.yaml", "providers.yml"}
        or name == ".env"
        or name.startswith((".env.", "id_rsa"))
        or name.endswith((".pem", ".key"))
    )


def _find_sensitive_paths(root: Path) -> list[Path]:
    found: list[Path] = []

    def walk_failed(error: OSError) -> None:
        raise SandboxExecutionError("sandbox_unrepresentable", f"无法审计敏感路径: {error}")

    for current, directories, files in os.walk(root, followlinks=False, onerror=walk_failed):
        current_path = Path(current)
        if ".git" in directories:
            if current_path != root:
                raise SandboxExecutionError("sandbox_unrepresentable", "嵌套 Git 工作树不可安全表示")
            directories.remove(".git")
        if ".git" in files and current_path != root:
            raise SandboxExecutionError("sandbox_unrepresentable", "嵌套 gitfile 不可安全表示")
        for name in tuple(directories):
            path = current_path / name
            if path.is_symlink():
                directories.remove(name)
                if _sensitive_name(name, directory=True):
                    raise SandboxExecutionError("sandbox_unrepresentable", f"敏感 carveout 不能是 symlink: {path}")
                continue
            if _sensitive_name(name, directory=True):
                found.append(path)
                directories.remove(name)
        found.extend(current_path / name for name in files if _sensitive_name(name, directory=False))
    return sorted(found)


def build_bwrap_plan(request: ExecutionRequest, *, executable: str | Path = "/usr/bin/bwrap") -> BwrapPlan:
    """从唯一 ExecutionRequest 构建 fail-closed 的 bwrap 参数。"""
    policy = request.policy
    if policy.network != "disabled":
        raise SandboxExecutionError("sandbox_unavailable", "H3 首发不开放 network=enabled")
    if policy.mode == "danger_full_access":
        raise SandboxExecutionError("sandbox_unavailable", "danger_full_access 不是沙箱执行模式")
    if os.name != "posix" or not Path("/proc").exists():
        raise SandboxExecutionError("sandbox_unavailable", "bwrap 执行仅支持 Linux")
    executable_path = Path(executable)
    if not executable_path.is_file() or not os.access(executable_path, os.X_OK):
        raise SandboxExecutionError("sandbox_unavailable", "bwrap 缺失或不可执行")

    root = request.scope.working_root
    if not root.is_dir():
        raise SandboxExecutionError("sandbox_unrepresentable", "working_root 必须是现有目录")
    _reject_symlink_components(root)
    if root == Path("/tmp") or root.is_relative_to(Path("/tmp/home")):
        raise SandboxExecutionError("sandbox_unrepresentable", "working_root 不能占用私有 tmp/HOME 挂载")
    cwd = Path(request.cwd)
    if not cwd.is_dir() or cwd.resolve() != cwd or not cwd.is_relative_to(root):
        raise SandboxExecutionError("sandbox_unrepresentable", "cwd 不可安全表示")
    _reject_symlink_components(cwd)
    if root not in policy.readable_roots:
        raise SandboxExecutionError("sandbox_unrepresentable", "working_root 不在 readable_roots 内")
    if any(item != root for item in policy.writable_roots):
        raise SandboxExecutionError("sandbox_unrepresentable", "S2 只支持 working_root 可写")
    if policy.mode == "read_only" and policy.writable_roots:
        raise SandboxExecutionError("sandbox_unrepresentable", "只读策略不能包含可写根")
    if policy.additional_toolchain_roots:
        raise SandboxExecutionError("toolchain_unavailable", "ToolchainGrant 由 H3-S3 提供")
    if any(not item.is_relative_to(root) for item in policy.readable_roots):
        raise SandboxExecutionError("sandbox_unrepresentable", "S2 不挂载未表示的额外 readable root")

    argv: list[str] = [
        str(executable_path),
        "--die-with-parent",
        "--new-session",
        "--unshare-user",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--unshare-net",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--tmpfs",
        "/",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind",
        "/bin",
        "/bin",
        "--ro-bind",
        "/lib",
        "/lib",
    ]
    if Path("/lib64").exists():
        argv.extend(("--ro-bind", "/lib64", "/lib64"))
    argv.extend(("--dir", "/etc"))
    for item in ("/etc/ld.so.cache", "/etc/passwd", "/etc/group"):
        if Path(item).exists():
            argv.extend(("--ro-bind", item, item))
    argv.extend(
        (
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--tmpfs",
            "/tmp/home",
            "--dir",
            "/tmp/home/tmp",
        )
    )
    for parent in _parent_chain(root):
        argv.extend(("--dir", str(parent)))
    argv.extend(("--bind" if root in policy.writable_roots else "--ro-bind", str(root), str(root)))

    git_path = root / ".git"
    if git_path.is_symlink() or (git_path.exists() and not git_path.is_dir()):
        raise SandboxExecutionError("sandbox_unrepresentable", "gitfile/linked worktree 需要独立保护，S2 拒绝")
    if git_path.is_dir():
        argv.extend(("--ro-bind", str(git_path), str(git_path)))
    for sensitive in _find_sensitive_paths(root):
        if sensitive.is_symlink():
            raise SandboxExecutionError("sandbox_unrepresentable", f"敏感 carveout 不能是 symlink: {sensitive}")
        if sensitive.is_dir():
            argv.extend(("--tmpfs", str(sensitive)))
        elif sensitive.exists():
            argv.extend(("--ro-bind", "/dev/null", str(sensitive)))

    # 根 tmpfs 只用于构造路径骨架；最终只读，避免在 /etc 或父链目录新建文件。
    argv.extend(("--remount-ro", "/tmp", "--remount-ro", "/"))

    for name in request.env:
        upper = name.upper()
        if (
            upper.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
            or upper
            in {
                "AUTHORIZATION",
                "COOKIE",
                "SSH_AUTH_SOCK",
                "ALL_PROXY",
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "FTP_PROXY",
                "NO_PROXY",
            }
            or upper.startswith(("AWS_", "AZURE_", "GOOGLE_CLOUD_"))
        ):
            raise SandboxExecutionError("sandbox_unavailable", f"敏感环境变量不允许进入 jail: {name}")

    env = {
        "PATH": _DEFAULT_PATH,
        "HOME": "/tmp/home",
        "TMPDIR": "/tmp/home/tmp",
        "USER": "nobody",
        "LANG": "C.UTF-8",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    env.update(request.env)
    env.update({"PATH": _DEFAULT_PATH, "HOME": "/tmp/home", "TMPDIR": "/tmp/home/tmp"})
    for name, value in sorted(env.items()):
        argv.extend(("--setenv", name, value))
    argv.extend(("--chdir", str(cwd), "--"))
    if isinstance(request.command, str):
        argv.extend(("/bin/sh", "-c", request.command))
    else:
        argv.extend(request.command)
    return BwrapPlan(argv=tuple(argv))


class _StreamState:
    def __init__(self, stream: Literal["stdout", "stderr"], policy: OutputPolicy) -> None:
        self.stream = stream
        self.policy = policy
        self.raw = bytearray()
        self.observed = 0
        self.emitted = 0
        self.allowance = min(policy.spool_bytes_per_stream, policy.spool_bytes_total_per_attempt // 2)

    def add(self, chunk: bytes) -> str:
        self.observed += len(chunk)
        remaining = max(0, self.allowance - len(self.raw))
        self.raw.extend(chunk[:remaining])
        preview_remaining = max(0, self.policy.preview_bytes_per_stream - self.emitted)
        visible = chunk[:preview_remaining]
        self.emitted += len(visible)
        return visible.decode("utf-8", errors="ignore")


class _BwrapExecutionHandle:
    def __init__(
        self,
        request: ExecutionRequest,
        process: asyncio.subprocess.Process,
        policy: OutputPolicy,
        on_settled: Callable[[], None],
    ) -> None:
        self._request = request
        self._process = process
        self._policy = policy
        self._on_settled = on_settled
        self._events: asyncio.Queue[ProcessEvent | None] = asyncio.Queue()
        self._done: asyncio.Future[ProcessResult] = asyncio.get_running_loop().create_future()
        self._result: ProcessResult | None = None
        self._sequence = 0
        self._started_at = monotonic()
        self._cancel_requested = asyncio.Event()
        self._grace_seconds = 0.1
        self._output_limit_reached = False
        self._stdout = _StreamState("stdout", policy)
        self._stderr = _StreamState("stderr", policy)
        self._task = asyncio.create_task(self._run())

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def _emit(self, event: ProcessEvent) -> None:
        self._events.put_nowait(
            replace(event, execution_id=self._request.execution_id, tool_call_id=self._request.tool_call_id)
        )

    async def _read_stream(self, reader: asyncio.StreamReader, state: _StreamState) -> None:
        while chunk := await reader.read(_READ_CHUNK_BYTES):
            data = state.add(chunk)
            if state.observed > state.allowance and state.policy.on_spool_limit == "terminate":
                self._output_limit_reached = True
                self._cancel_requested.set()
            if data:
                event_type = ProcessEvent.stdout if state.stream == "stdout" else ProcessEvent.stderr
                self._emit(event_type(sequence=self._next_sequence(), data=data))

    async def _run(self) -> None:
        self._emit(ProcessEvent.started(sequence=self._next_sequence()))
        assert self._process.stdout is not None and self._process.stderr is not None
        readers = [
            asyncio.create_task(self._read_stream(self._process.stdout, self._stdout)),
            asyncio.create_task(self._read_stream(self._process.stderr, self._stderr)),
        ]
        wait_task = asyncio.create_task(self._process.wait())
        cancel_task = asyncio.create_task(self._cancel_requested.wait())
        timeout = self._request.policy.limits.wall_seconds
        timed_out = False
        cancelled = False
        try:
            done, _ = await asyncio.wait({wait_task, cancel_task}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if wait_task not in done:
                timed_out = cancel_task not in done
                cancelled = not timed_out
                self._process.terminate()
                try:
                    await asyncio.wait_for(asyncio.shield(wait_task), self._grace_seconds)
                except TimeoutError:
                    self._process.kill()
                    await wait_task
            await asyncio.gather(*readers)
            cancelled = cancelled or self._output_limit_reached
            await self._settle(
                wait_task.result(),
                timed_out=timed_out,
                cancelled=cancelled,
                output_limit_reached=self._output_limit_reached,
            )
        finally:
            cancel_task.cancel()
            await asyncio.gather(cancel_task, *readers, wait_task, return_exceptions=True)

    async def _settle(
        self, returncode: int, *, timed_out: bool, cancelled: bool, output_limit_reached: bool = False
    ) -> None:
        stdout_raw = bytes(self._stdout.raw)
        stderr_raw = bytes(self._stderr.raw)
        stdout_preview, stdout_omitted = _bounded_preview(stdout_raw, self._policy.preview_bytes_per_stream)
        stderr_preview, stderr_omitted = _bounded_preview(stderr_raw, self._policy.preview_bytes_per_stream)
        stdout_spool = SpoolMetadata(
            stream="stdout",
            observed_bytes=self._stdout.observed,
            stored_bytes=len(stdout_raw),
            artifact_truncated=len(stdout_raw) < self._stdout.observed,
            sha256=hashlib.sha256(stdout_raw).hexdigest(),
        )
        stderr_spool = SpoolMetadata(
            stream="stderr",
            observed_bytes=self._stderr.observed,
            stored_bytes=len(stderr_raw),
            artifact_truncated=len(stderr_raw) < self._stderr.observed,
            sha256=hashlib.sha256(stderr_raw).hexdigest(),
        )
        for state, spool in ((self._stdout, stdout_spool), (self._stderr, stderr_spool)):
            if state.observed > state.emitted or spool.artifact_truncated:
                self._emit(ProcessEvent.truncated(sequence=self._next_sequence(), data=state.stream))
        combined, combined_omitted = _bounded_preview(
            "\n".join(part for part in (stdout_preview, stderr_preview) if part).encode("utf-8"),
            self._policy.preview_bytes_total,
        )
        truncated = any(
            (
                stdout_omitted,
                stderr_omitted,
                combined_omitted,
                stdout_spool.artifact_truncated,
                stderr_spool.artifact_truncated,
            )
        )
        result = ProcessResult(
            exit_code=None if timed_out or cancelled else returncode,
            duration_seconds=max(0.0, monotonic() - self._started_at),
            timed_out=timed_out,
            cancelled=cancelled,
            output_preview=combined,
            stdout_preview=stdout_preview,
            stderr_preview=stderr_preview,
            stdout_omitted_bytes=stdout_omitted + max(0, self._stdout.observed - len(stdout_raw)),
            stderr_omitted_bytes=stderr_omitted + max(0, self._stderr.observed - len(stderr_raw)),
            stdout_spool=stdout_spool,
            stderr_spool=stderr_spool,
            output_truncated=truncated,
            output_limit_reached=output_limit_reached,
        )
        if self._result is not None:
            return
        if result.timed_out:
            event_name = "execution.bwrap.timed_out"
        elif result.cancelled:
            event_name = "execution.bwrap.cancelled"
        elif result.exit_code == 0:
            event_name = "execution.bwrap.completed"
        else:
            event_name = "execution.bwrap.failed"
        _LOGGER.info(
            event_name,
            extra={
                "operation_id": self._request.operation_id,
                "run_id": self._request.run_id,
                "attempt_id": self._request.attempt_id,
                "execution_id": self._request.execution_id,
                "tool_call_id": self._request.tool_call_id,
                "exit_code": result.exit_code,
            },
        )
        self._result = result
        self._emit(
            ProcessEvent.exited(
                sequence=self._next_sequence(), exit_code=result.exit_code, timed_out=timed_out, cancelled=cancelled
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

    async def wait(self) -> ProcessResult:
        return await asyncio.shield(self._done)

    async def cancel(self, *, grace_seconds: float) -> ProcessResult:
        if self._result is not None:
            return self._result
        self._grace_seconds = max(0.0, grace_seconds)
        self._cancel_requested.set()
        return await self.wait()


class BwrapExecutionBackend:
    def __init__(self, *, executable: str | Path = "/usr/bin/bwrap", output_policy: OutputPolicy | None = None) -> None:
        self._executable = executable
        self._output_policy = output_policy
        self._active: set[_BwrapExecutionHandle] = set()
        self._closed = False

    async def start(self, request: ExecutionRequest) -> ExecutionHandle:
        if self._closed:
            raise RuntimeError("ExecutionBackend is closed")
        plan = build_bwrap_plan(request, executable=self._executable)
        try:
            process = await asyncio.create_subprocess_exec(
                *plan.argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={},
            )
        except (FileNotFoundError, PermissionError, OSError) as exc:
            raise SandboxExecutionError("sandbox_start_failed", "bwrap 启动失败；未执行 Host 命令") from exc
        policy = self._output_policy or OutputPolicy.from_legacy_limit(self._request_output_limit(request))
        handle = _BwrapExecutionHandle(request, process, policy, lambda: self._active.discard(handle))
        self._active.add(handle)
        return handle

    @staticmethod
    def _request_output_limit(request: ExecutionRequest) -> int:
        limit = request.policy.limits.output_bytes
        return 64 * 1024 if limit is None else max(1, min(limit, 64 * 1024))

    async def close(self) -> None:
        self._closed = True
        await asyncio.gather(*(handle.cancel(grace_seconds=0.1) for handle in tuple(self._active)))

    @property
    def active_execution_count(self) -> int:
        return len(self._active)
