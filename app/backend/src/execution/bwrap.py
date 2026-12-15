"""Linux bubblewrap 执行适配器。

唯一 Host 进程入口是 bwrap 本身；命令只在 jail 内执行。进程身份复核和
命名空间回收由 execution.process 负责，不在此实现持久 Artifact。
"""

from __future__ import annotations

import asyncio
import codecs
import logging
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Literal

from application.runs.execution import ExecutionHandle
from domain.execution import ExecutionRequest, OutputPolicy, ProcessEvent, ProcessResult, SpoolMetadata
from domain.policy import SandboxPolicy
from domain.toolchain import COMMAND_MOUNT
from execution.fake import _bounded_preview
from execution.process import ProcessRef
from execution.spool import ExecutionSpool, SpoolStream
from execution.toolchain import ToolchainDoctor, ToolchainGrant, ToolchainUnavailable

_LOGGER = logging.getLogger("syncore.workbench.execution")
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


def _reject_sensitive_env(name: str) -> None:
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


def _validate_toolchain(toolchain: ToolchainGrant, policy: SandboxPolicy) -> None:
    try:
        toolchain.verify_integrity()
    except ToolchainUnavailable as exc:
        raise SandboxExecutionError("toolchain_unavailable", "ToolchainGrant manifest 已变化") from exc
    if not toolchain.executables or not toolchain.roots or not toolchain.path:
        raise SandboxExecutionError("toolchain_unavailable", "ToolchainGrant 为空")
    if any(root.read_only is not True for root in toolchain.roots):
        raise SandboxExecutionError("toolchain_unavailable", "ToolchainGrant root 必须只读")
    declared_roots = {root.host_realpath for root in toolchain.roots}
    policy_roots = set(policy.additional_toolchain_roots)
    if declared_roots != policy_roots:
        raise SandboxExecutionError("toolchain_unavailable", "policy 与 ToolchainGrant roots 不一致")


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


def build_bwrap_plan(
    request: ExecutionRequest,
    *,
    executable: str | Path = "/usr/bin/bwrap",
    toolchain: ToolchainGrant | None = None,
) -> BwrapPlan:
    """从唯一 ExecutionRequest 构建 fail-closed 的 bwrap 参数。

    toolchain=None 保留 S2 的显式系统模式；提供 grant 时，policy 必须声明
    完全相同的 roots，且 PATH/env 只来自 grant。生产 Shell 强制要求 grant。
    """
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
    git_path = root / ".git"
    writable = set(policy.writable_roots)
    if not writable <= {root, git_path}:
        raise SandboxExecutionError("sandbox_unrepresentable", "只允许 working_root 与 .git 升级写入")
    if git_path in writable and root not in writable:
        raise SandboxExecutionError("sandbox_unrepresentable", ".git 写入必须有 working_root 写入基础")
    if policy.mode == "read_only" and policy.writable_roots:
        raise SandboxExecutionError("sandbox_unrepresentable", "只读策略不能包含可写根")
    if toolchain is None:
        if policy.additional_toolchain_roots:
            raise SandboxExecutionError("toolchain_unavailable", "未提供 ToolchainGrant")
    else:
        _validate_toolchain(toolchain, policy)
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
    if toolchain is not None:
        created_dirs: set[Path] = set()
        command_dirs: list[Path] = []
        for toolchain_root in toolchain.roots:
            for parent in _parent_chain(toolchain_root.mount_path):
                if parent not in created_dirs:
                    argv.extend(("--dir", str(parent)))
                    created_dirs.add(parent)
            if toolchain_root.mount_path.is_relative_to(COMMAND_MOUNT):
                # 独立命令目录只投影逐项校验的文件，不能把整个系统 bin 加入授权 PATH。
                target = toolchain_root.mount_path
                command_dirs.append(target)
                created_dirs.add(target)
                argv.extend(("--tmpfs", str(target)))
                for item in toolchain.executables:
                    if item.mount_path.parent != target:
                        continue
                    if item.mount_path != target / item.name or not item.host_realpath.is_relative_to(
                        toolchain_root.host_realpath
                    ):
                        raise SandboxExecutionError("toolchain_unavailable", "独立命令的来源或挂载名不匹配")
                    argv.extend(("--ro-bind", str(item.host_realpath), str(item.mount_path)))
            else:
                argv.extend(("--ro-bind", str(toolchain_root.host_realpath), str(toolchain_root.mount_path)))
        # 若声明的根有父子关系，先挂完子目录再从内向外锁定。
        for target in reversed(command_dirs):
            argv.extend(("--remount-ro", str(target)))
    for parent in _parent_chain(root):
        argv.extend(("--dir", str(parent)))
    argv.extend(("--bind" if root in policy.writable_roots else "--ro-bind", str(root), str(root)))

    if git_path.is_symlink() or (git_path.exists() and not git_path.is_dir()):
        raise SandboxExecutionError("sandbox_unrepresentable", "gitfile/linked worktree 需要独立保护，S2 拒绝")
    if git_path.is_dir():
        git_mode = "--bind" if git_path in writable else "--ro-bind"
        argv.extend((git_mode, str(git_path), str(git_path)))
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
        _reject_sensitive_env(name)

    if toolchain is None:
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
    else:
        for name in toolchain.env:
            _reject_sensitive_env(name)
            if name.upper() in {"PATH", "HOME", "TMPDIR", "USER"}:
                raise SandboxExecutionError("toolchain_unavailable", f"grant env 不能覆盖保留变量: {name}")
        env = {
            "HOME": "/tmp/home",
            "TMPDIR": "/tmp/home/tmp",
            "USER": "nobody",
            "GIT_OPTIONAL_LOCKS": "0",
        }
        env.update(toolchain.env)
        env["PATH"] = os.pathsep.join(item.as_posix() for item in toolchain.path)
    for name, value in sorted(env.items()):
        argv.extend(("--setenv", name, value))
    argv.extend(("--chdir", str(cwd), "--"))
    if isinstance(request.command, str):
        argv.extend(("/bin/sh", "-c", request.command))
    else:
        argv.extend(request.command)
    return BwrapPlan(argv=tuple(argv))


class _StreamState:
    def __init__(self, stream: Literal["stdout", "stderr"], policy: OutputPolicy, store: ExecutionSpool) -> None:
        self.stream = stream
        self.policy = policy
        self.raw = bytearray()
        self.spool = SpoolStream(store, policy)
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="ignore")
        self.observed = 0
        self.emitted = 0

    async def add(self, chunk: bytes) -> str:
        self.observed += len(chunk)
        # 保留首尾各一个 preview 窗口，不依赖 spool 写入是否被截断。
        limit = self.policy.preview_bytes_per_stream
        self.raw.extend(chunk)
        if len(self.raw) > 2 * limit:
            del self.raw[limit:-limit]
        await self.spool.write(chunk)
        preview_remaining = max(0, self.policy.preview_bytes_per_stream - self.emitted)
        visible = chunk[:preview_remaining]
        self.emitted += len(visible)
        return self.decoder.decode(visible)

    def metadata(self) -> SpoolMetadata:
        return SpoolMetadata(
            stream=self.stream,
            observed_bytes=self.observed,
            stored_bytes=self.spool.stored,
            artifact_truncated=self.spool.stored < self.observed,
            sha256=self.spool.digest.hexdigest(),
            artifact_id=self.spool.artifact_id if self.spool.stored else None,
        )


class _BwrapExecutionHandle:
    def __init__(
        self,
        request: ExecutionRequest,
        process: asyncio.subprocess.Process,
        policy: OutputPolicy,
        store: ExecutionSpool,
        on_settled: Callable[[], None],
    ) -> None:
        self._request = request
        self._policy_hash = request.policy_hash
        self._process = process
        self._launcher = ProcessRef(request.execution_id, process.pid)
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
        self._stdout = _StreamState("stdout", policy, store)
        self._stderr = _StreamState("stderr", policy, store)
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
            data = await state.add(chunk)
            if (
                state.spool.limit_reached
                and state.policy.on_spool_limit == "terminate"
                and not self._cancel_requested.is_set()
            ):
                self._output_limit_reached = True
                self._cancel_requested.set()
            if data:
                event_type = ProcessEvent.stdout if state.stream == "stdout" else ProcessEvent.stderr
                self._emit(event_type(sequence=self._next_sequence(), data=data))

    async def _run(self) -> None:
        self._emit(ProcessEvent.started(sequence=self._next_sequence(), identity=self._launcher.identity))
        assert self._process.stdout is not None and self._process.stderr is not None
        readers = [
            asyncio.create_task(self._read_stream(self._process.stdout, self._stdout)),
            asyncio.create_task(self._read_stream(self._process.stderr, self._stderr)),
        ]
        wait_task = asyncio.create_task(self._process.wait())
        cancel_task = asyncio.create_task(self._cancel_requested.wait())
        timeout = self._request.policy.limits.wall_seconds
        if self._request.timeout_seconds is not None:
            timeout = self._request.timeout_seconds if timeout is None else min(timeout, self._request.timeout_seconds)
        unknown = False
        timed_out = False
        cancelled = False
        try:
            done, _ = await asyncio.wait({wait_task, cancel_task}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if wait_task not in done:
                cancelled = self._cancel_requested.is_set()
                timed_out = not cancelled
                # 先固定终止原因；TERM 处理器追加的输出不能将超时改写为配额取消。
                self._cancel_requested.set()
                unknown = await self._launcher.stop(wait_task, self._grace_seconds)
            # 身份失配或内核拒绝信号时不能无限等 EOF，也不能关闭整个
            # subprocess transport（其 close 会再次向数字 PID 发送 KILL）。
            _, pending = await asyncio.wait({wait_task, *readers}, timeout=0.5)
            if pending:
                unknown = True
                for reader in (self._process.stdout, self._process.stderr):
                    # CPython asyncio 的 StreamReader 没有公共 close；仅关闭本端读管道。
                    reader._transport.close()
            unknown |= any(task.done() and task.exception() is not None for task in readers)
        finally:
            tasks = [cancel_task, *readers, wait_task]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._launcher.close()
        returncode = self._process.returncode
        await self._settle(
            returncode,
            timed_out=timed_out,
            cancelled=cancelled or self._output_limit_reached,
            output_limit_reached=self._output_limit_reached,
            unknown_side_effects=unknown or returncode is None or returncode < 0,
        )

    async def _settle(
        self,
        returncode: int | None,
        *,
        timed_out: bool,
        cancelled: bool,
        output_limit_reached: bool,
        unknown_side_effects: bool,
    ) -> None:
        stdout_raw = bytes(self._stdout.raw)
        stderr_raw = bytes(self._stderr.raw)
        stdout_preview, stdout_omitted = _bounded_preview(stdout_raw, self._policy.preview_bytes_per_stream)
        stderr_preview, stderr_omitted = _bounded_preview(stderr_raw, self._policy.preview_bytes_per_stream)
        stdout_spool = self._stdout.metadata()
        stderr_spool = self._stderr.metadata()
        for state, spool in ((self._stdout, stdout_spool), (self._stderr, stderr_spool)):
            if state.spool.error:
                self._emit(
                    ProcessEvent.failed(sequence=self._next_sequence(), data=f"{state.spool.error}:{state.stream}")
                )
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
            unknown_side_effects=unknown_side_effects,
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
                "event": event_name,
                "context": {
                    "execution_id": self._request.execution_id,
                    "tool_call_id": self._request.tool_call_id,
                    "exit_code": result.exit_code,
                    "unknown_side_effects": result.unknown_side_effects,
                    "policy_hash": self._policy_hash,
                },
            },
        )
        self._result = result
        self._emit(
            ProcessEvent.exited(
                sequence=self._next_sequence(), exit_code=result.exit_code, timed_out=timed_out, cancelled=cancelled
            )
        )
        self._events.put_nowait(None)
        self._on_settled()
        self._done.set_result(result)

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
        if not self._cancel_requested.is_set():
            self._grace_seconds = min(5.0, max(0.0, grace_seconds))
            self._cancel_requested.set()
        return await self.wait()


class BwrapExecutionBackend:
    def __init__(
        self,
        *,
        executable: str | Path = "/usr/bin/bwrap",
        output_policy: OutputPolicy | None = None,
        spool_root: Path | None = None,
        toolchain: ToolchainGrant | None = None,
        require_toolchain: bool = False,
    ) -> None:
        self._spool_root = spool_root
        self._executable = executable
        self._toolchain = toolchain
        self._require_toolchain = require_toolchain
        self._output_policy = output_policy
        self._active: set[_BwrapExecutionHandle] = set()
        self._closed = False
        self._starting: set[asyncio.Task] = set()

    async def start(self, request: ExecutionRequest) -> ExecutionHandle:
        if self._closed:
            raise RuntimeError("ExecutionBackend is closed")
        # 准入和登记之间没有 await；调用方连续取消也不能取消 backend 的启动或回收。
        launching = asyncio.create_task(self._launch(request))
        self._starting.add(launching)
        launching.add_done_callback(self._starting.discard)
        try:
            return await asyncio.shield(launching)
        except asyncio.CancelledError:
            cleanup = asyncio.create_task(self._cancel_start(launching))
            self._starting.add(cleanup)
            cleanup.add_done_callback(self._starting.discard)
            await asyncio.shield(cleanup)
            raise

    async def _cancel_start(self, launching: asyncio.Task[ExecutionHandle]) -> None:
        try:
            handle = await launching
        except SandboxExecutionError:
            return
        await handle.cancel(grace_seconds=0.1)

    async def _launch(self, request: ExecutionRequest) -> ExecutionHandle:
        if self._require_toolchain and self._toolchain is None:
            raise SandboxExecutionError("toolchain_unavailable", "生产 Shell 必须显式提供 ToolchainGrant")
        if self._toolchain is not None:
            try:
                ToolchainDoctor().verify(
                    self._toolchain,
                    workspace_roots=(request.scope.working_root,),
                    writable_roots=request.policy.writable_roots,
                )
            except ToolchainUnavailable as exc:
                raise SandboxExecutionError("toolchain_unavailable", "ToolchainGrant spawn 前复核失败") from exc
        plan = build_bwrap_plan(request, executable=self._executable, toolchain=self._toolchain)
        if not ProcessRef.supported():
            raise SandboxExecutionError("sandbox_unavailable", "bwrap 生命周期需要 Linux pidfd 和可读的 procfs")
        root = self._spool_root or request.scope.runtime_home / "execution_spool"
        # Host 产物不可经工作根或只读系统 bind 暴露给沙箱。
        mounted = (request.scope.working_root, Path("/usr"), Path("/bin"), Path("/lib"), Path("/lib64"))
        if (
            root.anchor != "/"
            or ".." in root.parts
            or any(root.is_relative_to(path) or path.is_relative_to(root) for path in mounted)
        ):
            raise SandboxExecutionError("sandbox_unrepresentable", "spool 根必须为沙箱挂载之外的 Host 绝对目录")
        _reject_symlink_components(root)
        store = ExecutionSpool(root, request.attempt_id)
        try:
            process = await asyncio.create_subprocess_exec(
                *plan.argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={},
                start_new_session=True,
            )
        except (FileNotFoundError, PermissionError, OSError) as exc:
            raise SandboxExecutionError("sandbox_start_failed", "bwrap 启动失败；未执行 Host 命令") from exc
        policy = self._output_policy or OutputPolicy.from_legacy_limit(self._request_output_limit(request))
        handle = _BwrapExecutionHandle(request, process, policy, store, lambda: self._active.discard(handle))
        self._active.add(handle)
        return handle

    @staticmethod
    def _request_output_limit(request: ExecutionRequest) -> int:
        limit = request.policy.limits.output_bytes
        return 64 * 1024 if limit is None else max(1, min(limit, 64 * 1024))

    async def close(self, *, grace_seconds: float = 0.1) -> None:
        self._closed = True
        # wait 不向 backend 持有的任务传播 close 调用方的取消。
        if self._starting:
            await asyncio.wait(tuple(self._starting))
        await asyncio.gather(*(handle.cancel(grace_seconds=grace_seconds) for handle in tuple(self._active)))

    @property
    def active_execution_count(self) -> int:
        return len(self._active)

    @property
    def toolchain_manifest_hash(self) -> str | None:
        return self._toolchain.manifest_hash if self._toolchain is not None else None
