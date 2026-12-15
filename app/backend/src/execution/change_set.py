"""H3 ChangeSet 阶段 A：私有 Git 快照、持久文件事实与 unified diff。

本模块只在 Host 进程内运行，不注册 Agent 工具、不写 RunTrace、不自动 commit
或 rollback。快照通过 plumbing 构造显式 tree，不经过用户 index 或 filters/hooks；
用户 index、objects 与 refs 只读，工作树只用于读取事实。
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import os
import shutil
import signal
import stat
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from domain.change_set import (
    ChangeSet,
    ChangeSetBaselineKind,
    ChangeSetFile,
    ChangeSetFileStatus,
    ChangeSetLimitation,
    ChangeSetSeries,
)
from domain.ownership import RuntimeScope

_DEFAULT_MAX_FILE_BYTES = 1024 * 1024
_DEFAULT_MAX_PATCH_BYTES = 8 * 1024 * 1024
_DEFAULT_GIT_TIMEOUT_SECONDS = 30.0
_SAFE_PATH = "/usr/bin:/bin"
_ZERO_OID = frozenset({"0" * 40, "0" * 64})
_GIT_CONFIG = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.untrackedCache=false",
    "-c",
    "core.splitIndex=false",
    "-c",
    "core.sparseCheckout=false",
    "-c",
    "core.autocrlf=false",
    "-c",
    "core.quotePath=false",
    "-c",
    "advice.addEmbeddedRepo=false",
)


class ChangeSetError(RuntimeError):
    """稳定的 ChangeSet 失败；code 供调用方分支，reason 只描述操作类别。"""

    def __init__(self, code: str, reason: str = "") -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}" if reason else code)


@dataclass(frozen=True, slots=True)
class ChangeSetBaseline:
    """写前基线的临时凭据；只用于同一个 Recorder 的 finish。"""

    token: str
    run_id: str
    attempt_id: str
    execution_id: str
    baseline_kind: ChangeSetBaselineKind
    baseline_digest: str
    created_at: str


@dataclass(frozen=True, slots=True)
class _GitResult:
    returncode: int
    stdout: bytes
    stderr: bytes


@dataclass(frozen=True, slots=True)
class _Repository:
    root: Path
    working_root: Path
    git_dir: Path
    objects: Path
    scratch: Path
    excludes: tuple[str, ...]

    @property
    def object_env(self) -> dict[str, str]:
        return {
            "GIT_OBJECT_DIRECTORY": str(self.scratch / "objects"),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(self.objects),
        }


@dataclass(frozen=True, slots=True)
class _Snapshot:
    tree: str
    digest: str
    created_at: str
    visible_paths: frozenset[str]
    ignored_paths: frozenset[str]
    has_submodules: bool


@dataclass(frozen=True, slots=True)
class _RawEntry:
    old_mode: str
    new_mode: str
    old_oid: str
    new_oid: str
    status: str
    old_path: bytes | None
    path: bytes


@dataclass(frozen=True, slots=True)
class _Numstat:
    additions: int
    deletions: int
    binary: bool


@dataclass(frozen=True, slots=True)
class _FileSource:
    mode: str
    fd: int | None = None
    data: bytes | None = None


@dataclass(slots=True)
class _PendingBaseline:
    baseline: ChangeSetBaseline
    repository: _Repository | None
    snapshot: _Snapshot | None
    consumed: bool = False


@dataclass(slots=True)
class _RunState:
    run_id: str
    repository: _Repository | None
    first_snapshot: _Snapshot | None
    first_baseline: ChangeSetBaseline
    latest_snapshot: _Snapshot | None
    attempts: list[ChangeSet] = field(default_factory=list)
    visible_paths: set[str] = field(default_factory=set)
    ignored_paths: set[str] = field(default_factory=set)
    unavailable_attempt: bool = False


class ChangeSetRecorder:
    """一个 Run 的私有 ChangeSet 捕获器；每个 Attempt 的 delta 与 Run 汇总分开保存。"""

    def __init__(
        self,
        scope: RuntimeScope,
        *,
        git_executable: str | None = None,
        max_file_bytes: int = _DEFAULT_MAX_FILE_BYTES,
        max_patch_bytes: int = _DEFAULT_MAX_PATCH_BYTES,
        git_timeout_seconds: float = _DEFAULT_GIT_TIMEOUT_SECONDS,
    ) -> None:
        if not isinstance(scope, RuntimeScope):
            raise TypeError("ChangeSetRecorder.scope 必须是 RuntimeScope")
        if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int) or max_file_bytes < 0:
            raise ValueError("ChangeSetRecorder.max_file_bytes 必须是非负整数")
        if isinstance(max_patch_bytes, bool) or not isinstance(max_patch_bytes, int) or max_patch_bytes < 0:
            raise ValueError("ChangeSetRecorder.max_patch_bytes 必须是非负整数")
        if isinstance(git_timeout_seconds, bool) or not isinstance(git_timeout_seconds, (int, float)):
            raise ValueError("ChangeSetRecorder.git_timeout_seconds 必须是正数")
        if git_timeout_seconds <= 0:
            raise ValueError("ChangeSetRecorder.git_timeout_seconds 必须是正数")
        executable = git_executable or shutil.which("git")
        self.scope = scope
        self._git = str(Path(executable).resolve()) if executable else None
        self._max_file_bytes = max_file_bytes
        self._max_patch_bytes = max_patch_bytes
        self._timeout = float(git_timeout_seconds)
        self._lock = asyncio.Lock()
        self._scratch: Path | None = None
        self._baselines: dict[str, _PendingBaseline] = {}
        self._runs: dict[str, _RunState] = {}
        self._attempt_ids: set[str] = set()
        self._closed = False

    async def __aenter__(self) -> ChangeSetRecorder:
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.close()

    async def begin(self, *, run_id: str, attempt_id: str, execution_id: str) -> ChangeSetBaseline:
        """抓写前基线；非 Git 工作区返回 unavailable 而不创建 scratch。"""
        async with self._lock:
            self._check_open()
            self._check_identity(run_id, "run_id")
            self._check_identity(attempt_id, "attempt_id")
            self._check_identity(execution_id, "execution_id")
            if attempt_id in self._attempt_ids:
                raise ChangeSetError("change_set_duplicate_attempt", attempt_id)
            self._attempt_ids.add(attempt_id)
            try:
                created_at = _now()
                repository = await self._locate()
                snapshot: _Snapshot | None = None
                if repository is not None:
                    state = self._runs.get(run_id)
                    extra = frozenset(state.visible_paths) if state is not None else frozenset()
                    blocked = frozenset(state.ignored_paths) if state is not None else frozenset()
                    snapshot = await self._snapshot(repository, extra_paths=extra, blocked_paths=blocked)
                baseline = ChangeSetBaseline(
                    token=uuid.uuid4().hex,
                    run_id=run_id,
                    attempt_id=attempt_id,
                    execution_id=execution_id,
                    baseline_kind="git_tree" if snapshot is not None else "unavailable",
                    baseline_digest=snapshot.digest if snapshot is not None else "",
                    created_at=snapshot.created_at if snapshot is not None else created_at,
                )
                self._baselines[baseline.token] = _PendingBaseline(
                    baseline=baseline,
                    repository=repository,
                    snapshot=snapshot,
                )
                return baseline
            except BaseException:
                self._attempt_ids.discard(attempt_id)
                raise

    async def discard(self, baseline: ChangeSetBaseline) -> None:
        """丢弃尚未 finish 的基线；用于审批消费/spawn 前失败，不生成 Attempt 证据。"""
        async with self._lock:
            self._check_open()
            pending = self._baselines.get(baseline.token)
            if pending is None or pending.consumed:
                return
            del self._baselines[baseline.token]
            self._attempt_ids.discard(baseline.attempt_id)

    async def finish(self, baseline: ChangeSetBaseline) -> ChangeSet:
        """抓写后树并与该 Attempt 的写前基线比较；成功后基线不可再次使用。"""
        async with self._lock:
            self._check_open()
            pending = self._baselines.get(baseline.token)
            if pending is None or pending.baseline != baseline:
                raise ChangeSetError("change_set_unknown_baseline")
            if pending.consumed:
                raise ChangeSetError("change_set_baseline_consumed")
            pending.consumed = True
            after: _Snapshot | None = None
            state = self._runs.get(baseline.run_id)
            if pending.repository is None or pending.snapshot is None:
                change_set = self._unavailable_change_set(baseline)
            else:
                extra = set(pending.snapshot.visible_paths)
                if state is not None:
                    extra.update(state.visible_paths)
                blocked = set(pending.snapshot.ignored_paths)
                if state is not None:
                    blocked.update(state.ignored_paths)
                after = await self._snapshot(
                    pending.repository,
                    extra_paths=frozenset(extra),
                    blocked_paths=frozenset(blocked),
                )
                blocked.update(after.ignored_paths)
                change_set = await self._change_set(
                    pending.repository,
                    before=pending.snapshot,
                    after=after,
                    run_id=baseline.run_id,
                    attempt_id=baseline.attempt_id,
                    execution_id=baseline.execution_id,
                    blocked_paths=frozenset(blocked),
                )
            if state is None:
                state = _RunState(
                    run_id=baseline.run_id,
                    repository=pending.repository,
                    first_snapshot=pending.snapshot,
                    first_baseline=baseline,
                    latest_snapshot=pending.snapshot,
                    visible_paths=set(pending.snapshot.visible_paths) if pending.snapshot is not None else set(),
                    ignored_paths=set(pending.snapshot.ignored_paths) if pending.snapshot is not None else set(),
                )
                self._runs[baseline.run_id] = state
            if state.repository is None and pending.repository is not None:
                state.repository = pending.repository
            state.unavailable_attempt = state.unavailable_attempt or pending.repository is None
            state.latest_snapshot = after
            if pending.snapshot is not None:
                state.visible_paths.update(pending.snapshot.visible_paths)
                state.ignored_paths.update(pending.snapshot.ignored_paths)
            if after is not None:
                state.visible_paths.update(after.visible_paths)
                state.ignored_paths.update(after.ignored_paths)
            state.attempts.append(change_set)
            return change_set

    async def aggregate(self, run_id: str) -> ChangeSetSeries:
        """以首个 Attempt 基线与最后 after 汇总；中途失去仓库时保持不完整。"""
        async with self._lock:
            self._check_open()
            state = self._runs.get(run_id)
            if state is None or not state.attempts:
                raise ChangeSetError("change_set_run_unknown", run_id)
            latest = state.attempts[-1]
            if (
                state.first_snapshot is None
                or state.latest_snapshot is None
                or state.unavailable_attempt
                or latest.baseline_kind == "unavailable"
            ):
                aggregate = self._unavailable_change_set(
                    ChangeSetBaseline(
                        token="aggregate",
                        run_id=run_id,
                        attempt_id=latest.attempt_id,
                        execution_id=latest.execution_id,
                        baseline_kind="unavailable",
                        baseline_digest="",
                        created_at=state.first_baseline.created_at,
                    )
                )
            else:
                if state.repository is None:
                    raise ChangeSetError("change_set_git_failed", "aggregate_repository")
                aggregate = await self._change_set(
                    state.repository,
                    before=state.first_snapshot,
                    after=state.latest_snapshot,
                    run_id=run_id,
                    attempt_id=latest.attempt_id,
                    execution_id=latest.execution_id,
                    baseline_created_at=state.first_baseline.created_at,
                    blocked_paths=frozenset(state.ignored_paths),
                )
            return ChangeSetSeries(run_id=run_id, attempts=tuple(state.attempts), aggregate=aggregate)

    async def close(self) -> None:
        """删除本 Recorder 独占的 scratch；失败保留状态以便重试。"""
        async with self._lock:
            scratch = self._scratch
            if scratch is not None:
                try:
                    await asyncio.to_thread(shutil.rmtree, scratch)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    raise ChangeSetError("change_set_cleanup_failed", type(exc).__name__) from exc
            self._closed = True
            self._scratch = None
            self._baselines.clear()
            self._runs.clear()
            self._attempt_ids.clear()

    def _check_open(self) -> None:
        if self._closed:
            raise ChangeSetError("change_set_recorder_closed")

    @staticmethod
    def _check_identity(value: str, field_name: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ChangeSetError("change_set_invalid_identity", field_name)
        if "\x00" in value:
            raise ChangeSetError("change_set_invalid_identity", field_name)

    def _base_env(self) -> dict[str, str]:
        home = (self._scratch / "home") if self._scratch is not None else self.scope.runtime_home
        return {
            "HOME": str(home),
            "PATH": _SAFE_PATH,
            "TMPDIR": str(home),
            "LANG": "C",
            "LC_ALL": "C",
            "TZ": "UTC",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "/bin/false",
        }

    async def _run_git(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: bytes | BinaryIO | None = None,
        check: bool = True,
    ) -> _GitResult:
        if self._git is None:
            raise ChangeSetError("change_set_git_unavailable")
        merged = self._base_env()
        if env:
            merged.update(env)
        config = list(_GIT_CONFIG)
        if self._scratch is not None:
            config.extend(
                [
                    "-c",
                    f"core.hooksPath={self._scratch / 'hooks'}",
                    "-c",
                    f"core.attributesFile={self._scratch / 'attributes'}",
                ]
            )
        try:
            stdin_pipe = isinstance(stdin, bytes)
            process = await asyncio.create_subprocess_exec(
                self._git,
                *config,
                *args,
                cwd=str(cwd),
                env=merged,
                stdin=asyncio.subprocess.PIPE
                if stdin_pipe
                else (stdin if stdin is not None else asyncio.subprocess.DEVNULL),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=os.name == "posix",
            )
        except OSError as exc:
            raise ChangeSetError("change_set_git_unavailable", type(exc).__name__) from exc
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(stdin if stdin_pipe else None),
                timeout=self._timeout,
            )
        except TimeoutError as exc:
            await _kill_process_tree(process)
            raise ChangeSetError("change_set_git_timeout", args[0] if args else "git") from exc
        except asyncio.CancelledError:
            await _kill_process_tree(process)
            raise
        result = _GitResult(process.returncode, stdout, stderr)
        if check and result.returncode != 0:
            raise ChangeSetError("change_set_git_failed", args[0] if args else "git")
        return result

    async def _locate(self) -> _Repository | None:
        if self._git is None:
            raise ChangeSetError("change_set_git_unavailable")
        result = await self._run_git(
            [
                "rev-parse",
                "--show-toplevel",
                "--absolute-git-dir",
                "--git-path",
                "objects",
            ],
            cwd=self.scope.working_root,
            check=False,
        )
        if result.returncode == 128 and b"not a git repository" in result.stderr.lower():
            return None
        if result.returncode != 0:
            raise ChangeSetError("change_set_git_failed", "rev-parse")
        lines = result.stdout.decode("utf-8", "strict").splitlines()
        if len(lines) != 3 or not all(lines):
            raise ChangeSetError("change_set_git_failed", "rev-parse")
        root, working_root, git_dir, objects = await asyncio.to_thread(
            _resolve_git_paths,
            lines,
            self.scope.working_root,
        )
        scratch = await asyncio.to_thread(self._ensure_scratch)
        excludes: list[str] = []
        runtime_home = self.scope.runtime_home.resolve()
        if runtime_home == working_root:
            raise ChangeSetError("change_set_scratch_unsafe")
        if runtime_home.is_relative_to(working_root):
            excludes.append(runtime_home.relative_to(working_root).as_posix())
        return _Repository(
            root=root,
            working_root=working_root,
            git_dir=git_dir,
            objects=objects,
            scratch=scratch,
            excludes=tuple(excludes),
        )

    def _ensure_scratch(self) -> Path:
        if self._scratch is not None:
            return self._scratch
        runtime_home = self.scope.runtime_home
        if runtime_home.is_symlink():
            raise ChangeSetError("change_set_scratch_unsafe")
        if runtime_home.exists() and not runtime_home.is_dir():
            raise ChangeSetError("change_set_scratch_unsafe")
        try:
            runtime_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as exc:
            raise ChangeSetError("change_set_scratch_unsafe", type(exc).__name__) from exc
        if not runtime_home.is_dir():
            raise ChangeSetError("change_set_scratch_unsafe")
        parent = runtime_home / "execution_changes"
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ChangeSetError("change_set_scratch_unsafe")
        scratch: Path | None = None
        try:
            parent.mkdir(mode=0o700, exist_ok=True)
            os.chmod(parent, 0o700)
            scratch = parent / uuid.uuid4().hex
            scratch.mkdir(mode=0o700)
            (scratch / "objects").mkdir(mode=0o700)
            (scratch / "home").mkdir(mode=0o700)
            (scratch / "hooks").mkdir(mode=0o700)
            (scratch / "attributes").write_bytes(b"")
            os.chmod(scratch / "attributes", 0o600)
            os.chmod(scratch, 0o700)
        except OSError as exc:
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
            raise ChangeSetError("change_set_scratch_unsafe", type(exc).__name__) from exc
        self._scratch = scratch
        return scratch

    async def _snapshot(
        self,
        repository: _Repository,
        *,
        extra_paths: frozenset[str],
        blocked_paths: frozenset[str] = frozenset(),
    ) -> _Snapshot:
        tracked_paths, untracked_paths, ignored_paths, submodules = await self._list_paths(repository)
        candidates = (tracked_paths | untracked_paths | set(extra_paths)) - ignored_paths - set(blocked_paths)
        candidates = candidates - set(repository.excludes)
        candidates = {
            path
            for path in candidates
            if not any(path == excluded or path.startswith(excluded + "/") for excluded in repository.excludes)
        }
        entries = await self._collect_entries(repository, candidates)
        tree = await self._build_tree(repository, entries)
        listed = await self._run_git(
            ["ls-tree", "-r", "-z", "--full-tree", tree],
            cwd=repository.root,
            env=repository.object_env,
        )
        digest = hashlib.sha256(listed.stdout).hexdigest()
        has_submodules = submodules
        return _Snapshot(
            tree=tree,
            digest=digest,
            created_at=_now(),
            visible_paths=frozenset(candidates),
            ignored_paths=frozenset(ignored_paths),
            has_submodules=has_submodules,
        )

    async def _list_paths(
        self,
        repository: _Repository,
    ) -> tuple[set[str], set[str], set[str], bool]:
        tracked = await self._run_git(
            ["ls-files", "-z", "--cached", "--stage", "--full-name", "--", "."],
            cwd=repository.working_root,
            env=repository.object_env,
        )
        untracked = await self._run_git(
            ["ls-files", "-z", "--others", "--exclude-standard", "--full-name", "--", "."],
            cwd=repository.working_root,
            env=repository.object_env,
        )
        ignored = await self._run_git(
            ["ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--full-name", "--", "."],
            cwd=repository.working_root,
            env=repository.object_env,
        )
        tracked_paths: set[str] = set()
        ignored_paths: set[str] = set()
        submodules = False
        for token in tracked.stdout.split(b"\0"):
            if not token:
                continue
            try:
                meta, raw_path = token.split(b"\t", 1)
            except ValueError as exc:
                raise ChangeSetError("change_set_git_failed", "ls-files") from exc
            mode = meta.split(b" ", 1)[0]
            path = self._from_repo_path(repository, raw_path)
            if path is None:
                continue
            if mode == b"160000":
                submodules = True
                continue
            tracked_paths.add(path)
        untracked_paths: set[str] = set()
        for raw_path in untracked.stdout.split(b"\0"):
            if not raw_path:
                continue
            if raw_path.endswith(b"/"):
                submodules = True
                continue
            path = self._from_repo_path(repository, raw_path)
            if path is not None:
                untracked_paths.add(path)
        for raw_path in ignored.stdout.split(b"\0"):
            if not raw_path:
                continue
            if raw_path.endswith(b"/"):
                continue
            path = self._from_repo_path(repository, raw_path)
            if path is not None:
                ignored_paths.add(path)
        return tracked_paths, untracked_paths, ignored_paths, submodules

    async def _collect_entries(
        self,
        repository: _Repository,
        candidates: set[str],
    ) -> dict[str, tuple[str, str]]:
        entries: dict[str, tuple[str, str]] = {}
        for path in sorted(candidates):
            source = await asyncio.to_thread(self._open_entry, repository, path)
            if source is None:
                continue
            try:
                if source.fd is not None:
                    handle = os.fdopen(source.fd, "rb", closefd=False)
                    try:
                        oid = await self._hash_stream(repository, handle)
                    finally:
                        handle.close()
                else:
                    if source.data is None:
                        raise ChangeSetError("change_set_file_unreadable", path)
                    oid = await self._hash_blob(repository, source.data)
            finally:
                if source.fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(source.fd)
            entries[path] = (source.mode, oid)
        return entries

    def _open_entry(self, repository: _Repository, path: str) -> _FileSource | None:
        parts = PurePosixPath(path).parts
        try:
            current = os.open(repository.working_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            raise ChangeSetError("change_set_file_unreadable", type(exc).__name__) from exc
        try:
            for part in parts[:-1]:
                try:
                    info = os.stat(part, dir_fd=current, follow_symlinks=False)
                except (FileNotFoundError, NotADirectoryError):
                    return None
                except OSError as exc:
                    raise ChangeSetError("change_set_file_unreadable", type(exc).__name__) from exc
                if stat.S_ISLNK(info.st_mode):
                    raise ChangeSetError("change_set_symlink_unattributed")
                if not stat.S_ISDIR(info.st_mode):
                    return None
                try:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                except (FileNotFoundError, NotADirectoryError):
                    return None
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise ChangeSetError("change_set_symlink_unattributed") from exc
                    raise ChangeSetError("change_set_file_unreadable", type(exc).__name__) from exc
                os.close(current)
                current = child
            name = parts[-1]
            try:
                info = os.stat(name, dir_fd=current, follow_symlinks=False)
            except (FileNotFoundError, NotADirectoryError):
                return None
            except OSError as exc:
                raise ChangeSetError("change_set_file_unreadable", type(exc).__name__) from exc
            if stat.S_ISLNK(info.st_mode):
                try:
                    target = os.readlink(os.fsencode(name), dir_fd=current)
                except OSError as exc:
                    raise ChangeSetError("change_set_file_unreadable", type(exc).__name__) from exc
                return _FileSource("120000", data=target)
            if stat.S_ISDIR(info.st_mode):
                return None
            if not stat.S_ISREG(info.st_mode):
                raise ChangeSetError("change_set_unsupported_file", path)
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=current)
            except (FileNotFoundError, NotADirectoryError):
                return None
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise ChangeSetError("change_set_symlink_unattributed") from exc
                raise ChangeSetError("change_set_file_unreadable", type(exc).__name__) from exc
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened):
                os.close(fd)
                raise ChangeSetError("change_set_file_changed", path)
            return _FileSource("100755" if opened.st_mode & 0o111 else "100644", fd=fd)
        finally:
            os.close(current)

    async def _hash_stream(self, repository: _Repository, stream: BinaryIO) -> str:
        result = await self._run_git(
            ["hash-object", "-w", "--no-filters", "--stdin"],
            cwd=repository.root,
            env=repository.object_env,
            stdin=stream,
        )
        return _checked_oid(result.stdout)

    async def _hash_blob(self, repository: _Repository, data: bytes) -> str:
        result = await self._run_git(
            ["hash-object", "-w", "--no-filters", "--stdin"],
            cwd=repository.root,
            env=repository.object_env,
            stdin=data,
        )
        return _checked_oid(result.stdout)

    async def _build_tree(
        self,
        repository: _Repository,
        entries: dict[str, tuple[str, str]],
    ) -> str:
        root: dict[str, object] = {}
        for path, value in entries.items():
            parts = path.split("/")
            node = root
            for part in parts[:-1]:
                child = node.get(part)
                if child is None:
                    child = {}
                    node[part] = child
                if not isinstance(child, dict):
                    raise ChangeSetError("change_set_invalid_path", path)
                node = child
            if parts[-1] in node:
                raise ChangeSetError("change_set_invalid_path", path)
            node[parts[-1]] = value
        return await self._emit_tree(repository, root)

    async def _emit_tree(self, repository: _Repository, node: dict[str, object]) -> str:
        lines: list[bytes] = []
        for name, value in sorted(node.items()):
            encoded = name.encode("utf-8")
            if isinstance(value, tuple):
                mode, oid = value
                lines.append(f"{mode} blob {oid}\t".encode("ascii") + encoded + b"\0")
            else:
                child = await self._emit_tree(repository, value)
                lines.append(b"040000 tree " + child.encode("ascii") + b"\t" + encoded + b"\0")
        result = await self._run_git(
            ["mktree", "-z"],
            cwd=repository.root,
            env=repository.object_env,
            stdin=b"".join(lines),
        )
        tree = result.stdout.strip().decode("ascii", "strict")
        if len(tree) not in {40, 64} or any(char not in "0123456789abcdef" for char in tree):
            raise ChangeSetError("change_set_git_failed", "mktree")
        return tree

    async def _change_set(
        self,
        repository: _Repository,
        *,
        before: _Snapshot,
        after: _Snapshot,
        run_id: str,
        attempt_id: str,
        execution_id: str,
        baseline_created_at: str | None = None,
        blocked_paths: frozenset[str] = frozenset(),
    ) -> ChangeSet:
        files: tuple[ChangeSetFile, ...] = ()
        patch = b""
        patch_oversized = False
        submodules = before.has_submodules or after.has_submodules
        if before.tree != after.tree:
            files, patch, diff_submodules, patch_oversized = await self._diff(repository, before, after, blocked_paths)
            submodules = submodules or diff_submodules
        limitations: list[ChangeSetLimitation] = ["ignored_shell_writes"]
        if submodules:
            limitations.append("submodule_unattributed")
        if patch_oversized:
            limitations.append("patch_oversized")
        return ChangeSet(
            change_set_id=uuid.uuid4().hex,
            run_id=run_id,
            attempt_id=attempt_id,
            execution_id=execution_id,
            baseline_kind="git_tree",
            baseline_digest=before.digest,
            baseline_created_at=baseline_created_at or before.created_at,
            files=files,
            complete=False,
            limitations=tuple(limitations),
            patch=patch,
            patch_sha256=hashlib.sha256(patch).hexdigest(),
        )

    async def _diff(
        self,
        repository: _Repository,
        before: _Snapshot,
        after: _Snapshot,
        blocked_paths: frozenset[str],
    ) -> tuple[tuple[ChangeSetFile, ...], bytes, bool, bool]:
        env = repository.object_env
        raw = await self._run_git(
            [
                "diff-tree",
                "-r",
                "-z",
                "-M",
                "--raw",
                "--no-abbrev",
                "--no-commit-id",
                before.tree,
                after.tree,
            ],
            cwd=repository.root,
            env=env,
        )
        stats = await self._run_git(
            ["diff-tree", "-r", "-z", "-M", "--numstat", "--no-commit-id", before.tree, after.tree],
            cwd=repository.root,
            env=env,
        )
        entries = _parse_raw(raw.stdout)
        numstat = _parse_numstat(stats.stdout)
        files: list[ChangeSetFile] = []
        patches: list[bytes] = []
        patch_bytes = 0
        patch_oversized = False
        submodules = False
        sizes = await self._object_sizes(entries, repository)
        for entry in entries:
            if entry.old_mode == "160000" or entry.new_mode == "160000":
                submodules = True
                continue
            stat_entry = numstat.get(entry.path)
            if stat_entry is None:
                raise ChangeSetError("change_set_git_failed", "numstat")
            old_path = self._diff_path(entry.old_path) if entry.old_path is not None else None
            path = self._diff_path(entry.path)
            if path in blocked_paths or (old_path is not None and old_path in blocked_paths):
                continue
            before_present = entry.status != "A"
            after_present = entry.status != "D"
            before_oid = entry.old_oid if before_present and entry.old_oid not in _ZERO_OID else None
            after_oid = entry.new_oid if after_present and entry.new_oid not in _ZERO_OID else None
            before_size = sizes.get(entry.old_oid) if before_oid is not None else None
            after_size = sizes.get(entry.new_oid) if after_oid is not None else None
            if (before_oid is not None) is not (before_size is not None):
                raise ChangeSetError("change_set_git_failed", "cat-file")
            if (after_oid is not None) is not (after_size is not None):
                raise ChangeSetError("change_set_git_failed", "cat-file")
            oversized = any(size > self._max_file_bytes for size in (before_size, after_size) if size is not None)
            binary = stat_entry.binary
            status = _status(entry.status)
            additions = 0 if binary or oversized else stat_entry.additions
            deletions = 0 if binary or oversized else stat_entry.deletions
            files.append(
                ChangeSetFile(
                    path=path,
                    old_path=old_path,
                    status=status,
                    binary=binary,
                    oversized=oversized,
                    before_hash=before_oid,
                    after_hash=after_oid,
                    before_bytes=before_size,
                    after_bytes=after_size,
                    additions=additions,
                    deletions=deletions,
                )
            )
            if not binary and not oversized and not patch_oversized:
                entry_patch = await self._patch_entry(repository, before.tree, after.tree, old_path, path)
                if patch_bytes + len(entry_patch) > self._max_patch_bytes:
                    patch_oversized = True
                    patches.clear()
                else:
                    patches.append(entry_patch)
                    patch_bytes += len(entry_patch)
        return tuple(files), b"".join(patches), submodules, patch_oversized

    async def _patch_entry(
        self,
        repository: _Repository,
        before: str,
        after: str,
        old_path: str | None,
        path: str,
    ) -> bytes:
        paths = [path]
        if old_path is not None and old_path != path:
            paths.insert(0, old_path)
        result = await self._run_git(
            [
                "diff-tree",
                "-r",
                "-p",
                "-M",
                "--no-commit-id",
                "--full-index",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                before,
                after,
                "--",
                *paths,
            ],
            cwd=repository.root,
            env={**repository.object_env, "GIT_LITERAL_PATHSPECS": "1"},
        )
        expected_old = (old_path or path).encode("utf-8")
        expected_new = path.encode("utf-8")
        expected = b"diff --git a/" + expected_old + b" b/" + expected_new
        kept: list[bytes] = []
        for section in _split_patch_sections(result.stdout):
            first_line = section.split(b"\n", 1)[0]
            if first_line == expected:
                kept.append(section)
        if not kept:
            raise ChangeSetError("change_set_git_failed", "patch")
        return b"".join(kept)

    async def _object_sizes(self, entries: list[_RawEntry], repository: _Repository) -> dict[str, int]:
        oids = {
            oid
            for entry in entries
            for oid in (entry.old_oid, entry.new_oid)
            if oid not in _ZERO_OID and entry.old_mode != "160000" and entry.new_mode != "160000"
        }
        if not oids:
            return {}
        payload = "".join(f"{oid}\n" for oid in sorted(oids)).encode("ascii")
        result = await self._run_git(
            ["cat-file", "--batch-check"],
            cwd=repository.root,
            env=repository.object_env,
            stdin=payload,
        )
        sizes: dict[str, int] = {}
        for line in result.stdout.decode("ascii", "strict").splitlines():
            parts = line.split(" ")
            if len(parts) != 3 or parts[1] != "blob":
                raise ChangeSetError("change_set_git_failed", "cat-file")
            sizes[parts[0]] = int(parts[2])
        return sizes

    def _from_repo_path(self, repository: _Repository, raw: bytes) -> str | None:
        text = _decode_path(raw)
        pure = PurePosixPath(text)
        try:
            absolute = repository.root.joinpath(*pure.parts)
        except ValueError as exc:
            raise ChangeSetError("change_set_invalid_path") from exc
        try:
            relative = absolute.relative_to(repository.working_root)
        except ValueError:
            return None
        return relative.as_posix()

    def _diff_path(self, raw: bytes) -> str:
        text = _decode_path(raw)
        _validate_relative_path(text)
        return text

    def _unavailable_change_set(self, baseline: ChangeSetBaseline) -> ChangeSet:
        return ChangeSet(
            change_set_id=uuid.uuid4().hex,
            run_id=baseline.run_id,
            attempt_id=baseline.attempt_id,
            execution_id=baseline.execution_id,
            baseline_kind="unavailable",
            baseline_digest="",
            baseline_created_at=baseline.created_at,
            files=(),
            complete=False,
            limitations=("non_git_workspace",),
            patch=b"",
            patch_sha256=hashlib.sha256(b"").hexdigest(),
        )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _resolve_git_paths(
    lines: list[str],
    scope_working_root: Path,
) -> tuple[Path, Path, Path, Path]:
    root = Path(lines[0]).resolve()
    working_root = scope_working_root.resolve()
    if working_root != root and not working_root.is_relative_to(root):
        raise ChangeSetError("change_set_path_outside_workspace")
    git_dir = Path(lines[1]).resolve()
    objects = (Path(lines[2]) if Path(lines[2]).is_absolute() else working_root / lines[2]).resolve()
    return root, working_root, git_dir, objects


async def _kill_process_tree(process: asyncio.subprocess.Process) -> None:
    if os.name == "posix":
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    else:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    await process.wait()


def _decode_path(raw: bytes) -> str:
    try:
        text = raw.decode("utf-8", "strict")
    except UnicodeDecodeError as exc:
        raise ChangeSetError("change_set_non_utf8_path") from exc
    _validate_relative_path(text)
    return text


def _validate_relative_path(text: str) -> None:
    if not text or "\\" in text or '"' in text or any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ChangeSetError("change_set_invalid_path")
    pure = PurePosixPath(text)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in text.split("/")):
        raise ChangeSetError("change_set_invalid_path")


def _checked_oid(data: bytes) -> str:
    oid = data.strip().decode("ascii", "strict")
    if len(oid) not in {40, 64} or any(char not in "0123456789abcdef" for char in oid):
        raise ChangeSetError("change_set_git_failed", "hash-object")
    return oid


def _split_patch_sections(data: bytes) -> list[bytes]:
    # Patch 只以 LF 分行；裸 CR 是正文，不能被 Python splitlines 当成换行。
    sections: list[bytes] = []
    current: list[bytes] | None = None
    for line in data.split(b"\n"):
        if line.startswith(b"diff --git "):
            if current is not None:
                sections.append(b"\n".join(current) + b"\n")
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        sections.append(b"\n".join(current))
    return sections


def _status(value: str) -> ChangeSetFileStatus:
    if value == "A":
        return "added"
    if value == "D":
        return "deleted"
    if value == "M":
        return "modified"
    if value == "T":
        return "type_changed"
    if value.startswith("R"):
        return "renamed"
    raise ChangeSetError("change_set_unsupported_diff_status", value)


def _parse_raw(data: bytes) -> list[_RawEntry]:
    tokens = data.split(b"\0")
    entries: list[_RawEntry] = []
    index = 0
    while index < len(tokens):
        header = tokens[index]
        index += 1
        if not header:
            continue
        if not header.startswith(b":"):
            raise ChangeSetError("change_set_git_failed", "raw")
        fields = header[1:].split(b" ")
        if len(fields) != 5:
            raise ChangeSetError("change_set_git_failed", "raw")
        old_mode, new_mode, old_oid, new_oid, status = (field.decode("ascii", "strict") for field in fields)
        if status.startswith("R"):
            if index + 1 >= len(tokens):
                raise ChangeSetError("change_set_git_failed", "raw")
            old_path, new_path = tokens[index], tokens[index + 1]
            index += 2
        else:
            if index >= len(tokens):
                raise ChangeSetError("change_set_git_failed", "raw")
            old_path = None
            new_path = tokens[index]
            index += 1
        entries.append(
            _RawEntry(
                old_mode=old_mode,
                new_mode=new_mode,
                old_oid=old_oid,
                new_oid=new_oid,
                status=status,
                old_path=old_path,
                path=new_path,
            )
        )
    return entries


def _parse_numstat(data: bytes) -> dict[bytes, _Numstat]:
    tokens = data.split(b"\0")
    result: dict[bytes, _Numstat] = {}
    index = 0
    while index < len(tokens):
        head = tokens[index]
        index += 1
        if not head:
            continue
        parts = head.split(b"\t", 2)
        if len(parts) != 3:
            raise ChangeSetError("change_set_git_failed", "numstat")
        added, deleted, path = parts
        if not path:
            if index + 1 >= len(tokens):
                raise ChangeSetError("change_set_git_failed", "numstat")
            index += 1
            path = tokens[index]
            index += 1
        binary = added == b"-" and deleted == b"-"
        try:
            additions = 0 if binary else int(added)
            deletions = 0 if binary else int(deleted)
        except ValueError as exc:
            raise ChangeSetError("change_set_git_failed", "numstat") from exc
        result[path] = _Numstat(additions=additions, deletions=deletions, binary=binary)
    return result
