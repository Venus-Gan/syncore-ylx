"""H3 ChangeSet 阶段 A：私有 Git 快照、持久文件事实与 unified diff。

本模块只在 Host 进程内运行，不注册 Agent 工具、不写 RunTrace、不自动 commit
或 rollback。Git 对象写入 runtime_home 下的私有 scratch object store；用户
index、objects 与 refs 只读，工作树只用于快照。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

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
_DEFAULT_GIT_TIMEOUT_SECONDS = 30.0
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
    index: Path
    object_format: str
    scratch: Path
    seed_index: Path | None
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
    has_gitlinks: bool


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


class ChangeSetRecorder:
    """一个 Run 的私有 ChangeSet 捕获器；每个 Attempt 的 delta 与 Run 汇总分开保存。"""

    def __init__(
        self,
        scope: RuntimeScope,
        *,
        git_executable: str | None = None,
        max_file_bytes: int = _DEFAULT_MAX_FILE_BYTES,
        git_timeout_seconds: float = _DEFAULT_GIT_TIMEOUT_SECONDS,
    ) -> None:
        if not isinstance(scope, RuntimeScope):
            raise TypeError("ChangeSetRecorder.scope 必须是 RuntimeScope")
        if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int) or max_file_bytes < 0:
            raise ValueError("ChangeSetRecorder.max_file_bytes 必须是非负整数")
        if isinstance(git_timeout_seconds, bool) or not isinstance(git_timeout_seconds, (int, float)):
            raise ValueError("ChangeSetRecorder.git_timeout_seconds 必须是正数")
        if git_timeout_seconds <= 0:
            raise ValueError("ChangeSetRecorder.git_timeout_seconds 必须是正数")
        executable = git_executable or shutil.which("git")
        self.scope = scope
        self._git = str(Path(executable).resolve()) if executable else None
        self._max_file_bytes = max_file_bytes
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
            created_at = _now()
            repository = await self._locate()
            snapshot: _Snapshot | None = None
            if repository is not None:
                snapshot = await self._snapshot(repository)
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
            if pending.repository is None or pending.snapshot is None:
                change_set = self._unavailable_change_set(baseline)
            else:
                after = await self._snapshot(pending.repository)
                change_set = await self._change_set(
                    pending.repository,
                    before=pending.snapshot,
                    after=after,
                    run_id=baseline.run_id,
                    attempt_id=baseline.attempt_id,
                    execution_id=baseline.execution_id,
                )
            state = self._runs.get(baseline.run_id)
            if state is None:
                state = _RunState(
                    run_id=baseline.run_id,
                    repository=pending.repository,
                    first_snapshot=pending.snapshot,
                    first_baseline=baseline,
                    latest_snapshot=pending.snapshot,
                )
                self._runs[baseline.run_id] = state
            if state.repository is None and pending.repository is not None:
                state.repository = pending.repository
            state.latest_snapshot = after
            state.attempts.append(change_set)
            return change_set

    async def aggregate(self, run_id: str) -> ChangeSetSeries:
        """以首个 Attempt 基线对比最后 after，同时保留每个 Attempt 的 delta。"""
        async with self._lock:
            self._check_open()
            state = self._runs.get(run_id)
            if state is None or not state.attempts:
                raise ChangeSetError("change_set_run_unknown", run_id)
            latest = state.attempts[-1]
            if state.first_snapshot is None or state.latest_snapshot is None or latest.baseline_kind == "unavailable":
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
                )
            return ChangeSetSeries(run_id=run_id, attempts=tuple(state.attempts), aggregate=aggregate)

    async def close(self) -> None:
        """删除本 Recorder 独占的 scratch；已返回的 ChangeSet 与 patch 不受影响。"""
        async with self._lock:
            self._closed = True
            scratch = self._scratch
            self._scratch = None
            self._baselines.clear()
            self._runs.clear()
            if scratch is not None:
                await asyncio.to_thread(shutil.rmtree, scratch, True)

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
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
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
        stdin: bytes | None = None,
        check: bool = True,
    ) -> _GitResult:
        if self._git is None:
            raise ChangeSetError("change_set_git_unavailable")
        merged = self._base_env()
        if env:
            merged.update(env)
        try:
            process = await asyncio.create_subprocess_exec(
                self._git,
                *_GIT_CONFIG,
                *args,
                cwd=str(cwd),
                env=merged,
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise ChangeSetError("change_set_git_unavailable", type(exc).__name__) from exc
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(stdin), timeout=self._timeout)
        except TimeoutError as exc:
            process.kill()
            await process.wait()
            raise ChangeSetError("change_set_git_timeout", args[0] if args else "git") from exc
        except asyncio.CancelledError:
            process.kill()
            await process.wait()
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
                "--git-path",
                "index",
                "--show-object-format",
            ],
            cwd=self.scope.working_root,
            check=False,
        )
        if result.returncode == 128 and b"not a git repository" in result.stderr.lower():
            return None
        if result.returncode != 0:
            raise ChangeSetError("change_set_git_failed", "rev-parse")
        lines = result.stdout.decode("utf-8", "strict").splitlines()
        if len(lines) != 5 or not all(lines):
            raise ChangeSetError("change_set_git_failed", "rev-parse")
        root, working_root, git_dir, objects, index = await asyncio.to_thread(
            _resolve_git_paths,
            lines,
            self.scope.working_root,
        )
        scratch = await asyncio.to_thread(self._ensure_scratch)
        seed = await asyncio.to_thread(self._seed_index, index, scratch)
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
            index=index,
            object_format=lines[4],
            scratch=scratch,
            seed_index=seed,
            excludes=tuple(excludes),
        )

    def _ensure_scratch(self) -> Path:
        if self._scratch is not None:
            return self._scratch
        runtime_home = self.scope.runtime_home
        if runtime_home.is_symlink():
            raise ChangeSetError("change_set_scratch_unsafe")
        runtime_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not runtime_home.is_dir():
            raise ChangeSetError("change_set_scratch_unsafe")
        parent = runtime_home / "execution_changes"
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ChangeSetError("change_set_scratch_unsafe")
        parent.mkdir(mode=0o700, exist_ok=True)
        if not parent.is_dir():
            raise ChangeSetError("change_set_scratch_unsafe")
        os.chmod(parent, 0o700)
        scratch = parent / uuid.uuid4().hex
        try:
            scratch.mkdir(mode=0o700)
            (scratch / "objects").mkdir(mode=0o700)
            (scratch / "home").mkdir(mode=0o700)
            os.chmod(scratch, 0o700)
        except OSError as exc:
            shutil.rmtree(scratch, ignore_errors=True)
            raise ChangeSetError("change_set_scratch_unsafe", type(exc).__name__) from exc
        self._scratch = scratch
        return scratch

    @staticmethod
    def _seed_index(index: Path, scratch: Path) -> Path | None:
        if not index.exists():
            return None
        seed = scratch / "seed-index"
        try:
            shutil.copyfile(index, seed)
        except OSError as exc:
            raise ChangeSetError("change_set_index_copy_failed", type(exc).__name__) from exc
        os.chmod(seed, 0o600)
        return seed

    async def _snapshot(self, repository: _Repository) -> _Snapshot:
        work_index = repository.scratch / f"index-{uuid.uuid4().hex}"
        if repository.seed_index is not None:
            shutil.copyfile(repository.seed_index, work_index)
            os.chmod(work_index, 0o600)
        env = {**repository.object_env, "GIT_INDEX_FILE": str(work_index)}
        path_args = ["--", "."]
        for excluded in repository.excludes:
            path_args.append(f":(exclude,literal){excluded}")
        try:
            await self._run_git(["add", "--all", *path_args], cwd=repository.working_root, env=env)
            written = await self._run_git(["write-tree"], cwd=repository.working_root, env=env)
            tree = written.stdout.strip().decode("ascii", "strict")
            if len(tree) not in {40, 64} or any(char not in "0123456789abcdef" for char in tree):
                raise ChangeSetError("change_set_git_failed", "write-tree")
            listed = await self._run_git(
                ["ls-tree", "-r", "-z", "--full-tree", tree],
                cwd=repository.working_root,
                env=repository.object_env,
            )
        finally:
            with contextlib.suppress(FileNotFoundError):
                work_index.unlink()
        digest = hashlib.sha256(listed.stdout).hexdigest()
        has_gitlinks = any(entry.startswith(b"160000 ") for entry in listed.stdout.split(b"\0") if entry)
        return _Snapshot(
            tree=tree,
            digest=digest,
            created_at=_now(),
            has_gitlinks=has_gitlinks,
        )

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
    ) -> ChangeSet:
        files: tuple[ChangeSetFile, ...] = ()
        patch = b""
        gitlinks = before.has_gitlinks or after.has_gitlinks
        if before.tree != after.tree:
            files, patch, diff_gitlinks = await self._diff(repository, before.tree, after.tree)
            gitlinks = gitlinks or diff_gitlinks
        limitations: list[ChangeSetLimitation] = ["ignored_shell_writes"]
        if gitlinks:
            limitations.append("submodule_unattributed")
        return ChangeSet(
            change_set_id=uuid.uuid4().hex,
            run_id=run_id,
            attempt_id=attempt_id,
            execution_id=execution_id,
            baseline_kind="git_tree",
            baseline_digest=before.digest,
            baseline_created_at=baseline_created_at or before.created_at,
            files=files,
            complete=True,
            limitations=tuple(limitations),
            patch=patch,
            patch_sha256=hashlib.sha256(patch).hexdigest(),
        )

    async def _diff(
        self,
        repository: _Repository,
        before: str,
        after: str,
    ) -> tuple[tuple[ChangeSetFile, ...], bytes, bool]:
        env = repository.object_env
        raw = await self._run_git(
            ["diff-tree", "-r", "-z", "-M", "--raw", "--no-abbrev", "--no-commit-id", before, after],
            cwd=repository.working_root,
            env=env,
        )
        stats = await self._run_git(
            ["diff-tree", "-r", "-z", "-M", "--numstat", "--no-commit-id", before, after],
            cwd=repository.working_root,
            env=env,
        )
        entries = _parse_raw(raw.stdout)
        numstat = _parse_numstat(stats.stdout)
        files: list[ChangeSetFile] = []
        patch_paths: set[str] = set()
        gitlinks = False
        sizes = await self._object_sizes(entries, repository)
        for entry in entries:
            if entry.old_mode == "160000" or entry.new_mode == "160000":
                gitlinks = True
                continue
            stat_entry = numstat.get(entry.path)
            if stat_entry is None:
                raise ChangeSetError("change_set_git_failed", "numstat")
            old_path = self._work_path(repository, entry.old_path) if entry.old_path is not None else None
            path = self._work_path(repository, entry.path)
            before_present = entry.status not in {"A"}
            after_present = entry.status not in {"D"}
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
            if not binary and not oversized:
                patch_paths.add(path)
                if old_path is not None:
                    patch_paths.add(old_path)
        patch = b""
        if patch_paths:
            patch = await self._patch(repository, before, after, sorted(patch_paths))
        return tuple(files), patch, gitlinks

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
            cwd=repository.working_root,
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

    async def _patch(self, repository: _Repository, before: str, after: str, paths: list[str]) -> bytes:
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
            cwd=repository.working_root,
            env={**repository.object_env, "GIT_LITERAL_PATHSPECS": "1"},
        )
        return result.stdout

    def _work_path(self, repository: _Repository, raw: bytes | None) -> str:
        if raw is None:
            raise ChangeSetError("change_set_invalid_path")
        try:
            text = raw.decode("utf-8", "strict")
        except UnicodeDecodeError as exc:
            raise ChangeSetError("change_set_non_utf8_path") from exc
        if not text or "\\" in text:
            raise ChangeSetError("change_set_invalid_path")
        pure = PurePosixPath(text)
        if pure.is_absolute() or any(part in {"", ".", ".."} for part in text.split("/")):
            raise ChangeSetError("change_set_invalid_path")
        try:
            relative = repository.root.joinpath(*pure.parts).relative_to(repository.working_root)
        except ValueError as exc:
            raise ChangeSetError("change_set_path_outside_workspace") from exc
        return relative.as_posix()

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
) -> tuple[Path, Path, Path, Path, Path]:
    root = Path(lines[0]).resolve()
    working_root = scope_working_root.resolve()
    if working_root != root and not working_root.is_relative_to(root):
        raise ChangeSetError("change_set_path_outside_workspace")
    git_dir = Path(lines[1]).resolve()
    objects = (Path(lines[2]) if Path(lines[2]).is_absolute() else working_root / lines[2]).resolve()
    index = (Path(lines[3]) if Path(lines[3]).is_absolute() else working_root / lines[3]).resolve()
    return root, working_root, git_dir, objects, index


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
