from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
from dataclasses import fields
from pathlib import Path

import pytest
from conftest import POSIX_ONLY, assert_private_mode

from domain.change_set import ChangeSet
from domain.ownership import RuntimeScope
from domain.policy import workspace_sandbox_policy
from execution.change_set import ChangeSetError, ChangeSetRecorder

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="需要 git")


def _git(repo: Path, *args: str, text: bool = True):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=text,
        check=False,
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(repo.parent / "home"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        },
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    home = tmp_path / "home"
    home.mkdir()
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "tests@example.invalid")
    _git(repo, "config", "user.name", "tests")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / ".gitignore").write_text("ignored.log\n", encoding="utf-8")
    (repo / "tracked.txt").write_text("tracked-before\n", encoding="utf-8")
    (repo / "dirty.txt").write_text("committed\n", encoding="utf-8")
    (repo / "pre_dirty.txt").write_text("preexisting-committed\n", encoding="utf-8")
    (repo / "unchanged.txt").write_text("same\n", encoding="utf-8")
    (repo / "deleted.txt").write_text("bye\n", encoding="utf-8")
    (repo / "old.txt").write_text("one\ntwo\n", encoding="utf-8")
    (repo / "binary.bin").write_bytes(b"\x00base")
    (repo / "large.txt").write_bytes(b"L" * 4096)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    (repo / "dirty.txt").write_text("dirty-before\n", encoding="utf-8")
    (repo / "pre_dirty.txt").write_text("preexisting-dirty\n", encoding="utf-8")
    _git(repo, "add", "dirty.txt", "pre_dirty.txt")
    (repo / "note.txt").write_text("note-before\n", encoding="utf-8")
    (repo / "ignored.log").write_text("baseline ignored\n", encoding="utf-8")
    return repo, home


def _apply_check(repo: Path, patch: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), "apply", "--check", "--reverse", "-"],
        input=patch,
        capture_output=True,
        check=False,
    )


def _scope(repo: Path, runtime_home: Path) -> RuntimeScope:
    return RuntimeScope.workspace(
        workspace_id="workspace",
        working_root=repo,
        runtime_home=runtime_home,
        policy=workspace_sandbox_policy(repo),
    )


def _state(repo: Path) -> tuple[str, tuple[tuple[str, str], ...], str]:
    git_dir = Path(_git(repo, "rev-parse", "--absolute-git-dir").strip())
    index = hashlib.sha256((git_dir / "index").read_bytes()).hexdigest()
    objects = []
    for path in sorted((git_dir / "objects").rglob("*")):
        if path.is_file():
            objects.append((path.relative_to(git_dir).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
    refs = _git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
    head = _git(repo, "rev-parse", "HEAD")
    return index, tuple(objects), refs + head


@needs_git
async def test_private_snapshot_covers_dirty_untracked_rename_binary_and_oversized(tmp_path):
    repo, home = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    before_state = _state(repo)
    before_hashes = {
        path: _git(repo, "hash-object", "--no-filters", path).strip() for path in ("dirty.txt", "note.txt")
    }
    watcher_mtime = (repo / "unchanged.txt").stat().st_mtime_ns
    recorder = ChangeSetRecorder(_scope(repo, runtime_home), max_file_bytes=128)
    try:
        baseline = await recorder.begin(run_id="run-1", attempt_id="attempt-1", execution_id="exec-1")
        (repo / "tracked.txt").write_text("tracked-after\n", encoding="utf-8")
        (repo / "dirty.txt").write_text("dirty-after\n", encoding="utf-8")
        (repo / "note.txt").write_text("note-after\n", encoding="utf-8")
        (repo / "new.txt").write_text("new\n", encoding="utf-8")
        (repo / "old.txt").rename(repo / "renamed.txt")
        (repo / "renamed.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
        (repo / "deleted.txt").unlink()
        (repo / "binary.bin").write_bytes(b"\x00changed")
        (repo / "large.txt").write_bytes(b"L" * 4097)
        (repo / "ignored.log").write_text("changed ignored\n", encoding="utf-8")
        after_worktree_state = {
            path.relative_to(repo).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in repo.rglob("*")
            if path.is_file() and ".git" not in path.parts
        }
        change_set = await recorder.finish(baseline)
        scratch = next((runtime_home / "execution_changes").iterdir())
        assert_private_mode(scratch)
    finally:
        await recorder.close()

    assert isinstance(change_set, ChangeSet)
    assert change_set.run_id == "run-1"
    assert change_set.attempt_id == "attempt-1"
    assert change_set.execution_id == "exec-1"
    assert change_set.baseline_kind == "git_tree"
    assert change_set.complete is True
    assert "ignored_shell_writes" in change_set.limitations
    assert change_set.baseline_digest and len(change_set.baseline_digest) == 64
    assert change_set.patch_sha256 == hashlib.sha256(change_set.patch).hexdigest()
    assert "tree" not in {item.name for item in fields(ChangeSet)}

    files = {item.path: item for item in change_set.files}
    assert "unchanged.txt" not in files
    assert "pre_dirty.txt" not in files
    assert "ignored.log" not in files
    assert files["dirty.txt"].status == "modified"
    assert files["dirty.txt"].before_hash == before_hashes["dirty.txt"]
    assert files["dirty.txt"].after_hash == _git(repo, "hash-object", "--no-filters", "dirty.txt").strip()
    assert files["note.txt"].before_hash == before_hashes["note.txt"]
    assert files["new.txt"].status == "added" and files["new.txt"].before_hash is None
    assert files["deleted.txt"].status == "deleted" and files["deleted.txt"].after_hash is None
    assert files["renamed.txt"].status == "renamed"
    assert files["renamed.txt"].old_path == "old.txt"
    assert files["binary.bin"].binary is True
    assert files["large.txt"].oversized is True
    assert files["large.txt"].additions == files["large.txt"].deletions == 0

    patch = change_set.patch.decode("utf-8")
    assert "diff --git a/dirty.txt b/dirty.txt" in patch
    assert "+dirty-after" in patch
    assert "rename from old.txt" in patch and "rename to renamed.txt" in patch
    assert "binary.bin" not in patch
    assert "large.txt" not in patch
    assert change_set.summary.files == 8
    assert change_set.summary.binary == 1
    assert change_set.summary.oversized == 1
    assert change_set.summary.renamed == 1
    applied = await asyncio.to_thread(_apply_check, repo, change_set.patch)
    assert applied.returncode == 0, applied.stderr

    assert _state(repo) == before_state
    assert (repo / "unchanged.txt").stat().st_mtime_ns == watcher_mtime
    after_finish = {
        path.relative_to(repo).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in repo.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }
    assert after_finish == after_worktree_state
    assert not (runtime_home / "execution_changes").exists() or not any((runtime_home / "execution_changes").iterdir())


@needs_git
async def test_non_git_workspace_finishes_incomplete_without_scratch(tmp_path):
    workspace = tmp_path / "plain"
    workspace.mkdir()
    (workspace / "file.txt").write_text("before\n", encoding="utf-8")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(workspace, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-n", attempt_id="attempt-n", execution_id="exec-n")
        (workspace / "file.txt").write_text("after\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
        series = await recorder.aggregate("run-n")
    finally:
        await recorder.close()
    assert change_set.baseline_kind == "unavailable"
    assert change_set.complete is False
    assert change_set.limitations == ("non_git_workspace",)
    assert change_set.files == ()
    assert change_set.patch == b""
    assert change_set.baseline_digest == ""
    assert series.aggregate.complete is False
    assert series.aggregate.limitations == ("non_git_workspace",)
    assert [item.attempt_id for item in series.attempts] == ["attempt-n"]
    assert not (runtime_home / "execution_changes").exists()


@needs_git
async def test_scratch_inside_worktree_is_excluded_from_the_snapshot(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = repo / ".agent-runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-i", attempt_id="attempt-i", execution_id="exec-i")
        (repo / "tracked.txt").write_text("tracked-inside\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    assert {item.path for item in change_set.files} == {"tracked.txt"}
    assert all(".agent-runtime" not in item.path for item in change_set.files)


@needs_git
async def test_multiple_attempts_keep_deltas_and_run_aggregate_uses_first_baseline(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        first = await recorder.begin(run_id="run-m", attempt_id="attempt-1", execution_id="exec-1")
        (repo / "first.txt").write_text("first\n", encoding="utf-8")
        first_set = await recorder.finish(first)
        second = await recorder.begin(run_id="run-m", attempt_id="attempt-2", execution_id="exec-2")
        (repo / "second.txt").write_text("second\n", encoding="utf-8")
        (repo / "first.txt").write_text("first changed\n", encoding="utf-8")
        second_set = await recorder.finish(second)
        series = await recorder.aggregate("run-m")
    finally:
        await recorder.close()

    assert {item.path for item in first_set.files} == {"first.txt"}
    assert {item.path for item in second_set.files} == {"first.txt", "second.txt"}
    assert [item.attempt_id for item in series.attempts] == ["attempt-1", "attempt-2"]
    assert series.aggregate.run_id == "run-m"
    assert series.aggregate.attempt_id == "attempt-2"
    assert series.aggregate.baseline_digest == first_set.baseline_digest
    assert {item.path for item in series.aggregate.files} == {"first.txt", "second.txt"}
    assert "+first changed" in series.aggregate.patch.decode("utf-8")
    assert "+second" in series.aggregate.patch.decode("utf-8")


@needs_git
async def test_baseline_can_only_be_finished_once(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-x", attempt_id="attempt-x", execution_id="exec-x")
        await recorder.finish(baseline)
        with pytest.raises(ChangeSetError) as error:
            await recorder.finish(baseline)
        assert error.value.code == "change_set_baseline_consumed"
    finally:
        await recorder.close()


@POSIX_ONLY
@needs_git
async def test_unsafe_scratch_and_non_utf8_path_fail_with_stable_codes(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (runtime_home / "execution_changes").symlink_to(outside, target_is_directory=True)
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    with pytest.raises(ChangeSetError) as unsafe:
        await recorder.begin(run_id="run-s", attempt_id="attempt-s", execution_id="exec-s")
    assert unsafe.value.code == "change_set_scratch_unsafe"
    await recorder.close()
    assert not any(outside.iterdir())

    (runtime_home / "execution_changes").unlink()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-u", attempt_id="attempt-u", execution_id="exec-u")
        name = b"bad-\xff.txt"
        fd = os.open(os.path.join(os.fsencode(repo), name), os.O_CREAT | os.O_WRONLY, 0o600)
        os.write(fd, b"before")
        os.close(fd)
        # 该路径不能进入 UTF-8 路径契约；捕获基线可以成功，变更比较必须失败关闭。
        changeable = repo / os.fsdecode(name)
        changeable.write_bytes(b"after")
        with pytest.raises(ChangeSetError) as invalid:
            await recorder.finish(baseline)
        assert invalid.value.code == "change_set_non_utf8_path"
    finally:
        await recorder.close()


@POSIX_ONLY
@needs_git
async def test_symlink_file_is_captured_by_target_text_without_following(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "link.txt").write_text("baseline\n", encoding="utf-8")
    _git(repo, "add", "link.txt")
    _git(repo, "commit", "-qm", "link base")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret outside\n", encoding="utf-8")
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-l", attempt_id="attempt-l", execution_id="exec-l")
        (repo / "link.txt").unlink()
        (repo / "link.txt").symlink_to(outside)
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    link = next(item for item in change_set.files if item.path == "link.txt")
    assert link.status == "type_changed" or link.status == "modified"
    patch = change_set.patch.decode("utf-8")
    assert str(outside) in patch
    assert "secret outside" not in patch
