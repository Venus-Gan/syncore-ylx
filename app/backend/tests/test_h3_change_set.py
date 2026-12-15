from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
import sys
from dataclasses import fields
from pathlib import Path

import pytest
from conftest import POSIX_ONLY, assert_private_mode

import execution.change_set as change_set_module
from domain.change_set import ChangeSet
from domain.ownership import RuntimeScope
from domain.policy import workspace_sandbox_policy
from execution.change_set import ChangeSetError, ChangeSetRecorder

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="需要 git")
LINUX_ONLY = pytest.mark.skipif(sys.platform != "linux", reason="需要 Linux /proc")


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


@POSIX_ONLY
@needs_git
async def test_private_snapshot_covers_dirty_untracked_rename_binary_and_oversized(tmp_path):
    repo, home = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    before_state = _state(repo)
    before_hashes = {
        path: _git(repo, "hash-object", "--no-filters", path).strip()
        for path in ("dirty.txt", "note.txt", "ignored.log")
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
            path.relative_to(repo).as_posix(): (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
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
    assert change_set.complete is False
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
        path.relative_to(repo).as_posix(): (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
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


@POSIX_ONLY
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


@POSIX_ONLY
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


@POSIX_ONLY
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
    assert link.status == "type_changed"
    patch = change_set.patch.decode("utf-8")
    assert str(outside) in patch
    assert "secret outside" not in patch


@POSIX_ONLY
@needs_git
async def test_repository_clean_filter_and_index_hook_are_never_executed(tmp_path):
    repo, _ = _repo(tmp_path)
    marker = tmp_path / "host-command-marker"
    filter_script = tmp_path / "clean-filter.sh"
    filter_script.write_text(f"#!/bin/sh\nprintf filter >> {marker}\ncat\n", encoding="utf-8")
    filter_script.chmod(0o755)
    process_script = tmp_path / "process-filter.sh"
    process_script.write_text(f"#!/bin/sh\nprintf process >> {marker}\ncat\n", encoding="utf-8")
    process_script.chmod(0o755)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    hook = hooks / "post-index-change"
    hook.write_text(f"#!/bin/sh\nprintf hook >> {marker}\n", encoding="utf-8")
    hook.chmod(0o755)
    _git(repo, "config", "filter.evil.clean", str(filter_script))
    _git(repo, "config", "filter.evil.process", str(process_script))
    _git(repo, "config", "core.hooksPath", str(hooks))
    (repo / ".gitattributes").write_text("*.txt filter=evil\n", encoding="utf-8")
    recorder = ChangeSetRecorder(_scope(repo, tmp_path / "runtime"))
    (tmp_path / "runtime").mkdir()
    try:
        baseline = await recorder.begin(run_id="run-f", attempt_id="attempt-f", execution_id="exec-f")
        (repo / "tracked.txt").write_text("filtered after\n", encoding="utf-8")
        await recorder.finish(baseline)
    finally:
        await recorder.close()
    assert not marker.exists()


@POSIX_ONLY
@needs_git
async def test_assume_unchanged_and_skip_worktree_do_not_hide_worktree_changes(tmp_path):
    repo, _ = _repo(tmp_path)
    _git(repo, "update-index", "--assume-unchanged", "tracked.txt")
    _git(repo, "update-index", "--skip-worktree", "unchanged.txt")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-i", attempt_id="attempt-i", execution_id="exec-i")
        (repo / "tracked.txt").write_text("assume after\n", encoding="utf-8")
        (repo / "unchanged.txt").write_text("skip after\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    paths = {item.path for item in change_set.files}
    assert "tracked.txt" in paths
    assert "unchanged.txt" in paths


@POSIX_ONLY
@needs_git
async def test_new_ignore_rule_does_not_report_preexisting_untracked_file_as_deleted(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "pre.log").write_text("preexisting\n", encoding="utf-8")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-g", attempt_id="attempt-g", execution_id="exec-g")
        (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    files = {item.path: item for item in change_set.files}
    assert "pre.log" not in files
    assert files[".gitignore"].status == "modified"
    assert change_set.complete is False
    assert "ignored_shell_writes" in change_set.limitations


@POSIX_ONLY
@needs_git
async def test_file_to_directory_swap_does_not_put_oversized_child_in_patch(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "swap").write_text("small\n", encoding="utf-8")
    _git(repo, "add", "swap")
    _git(repo, "commit", "-qm", "swap file")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home), max_file_bytes=8)
    try:
        baseline = await recorder.begin(run_id="run-s", attempt_id="attempt-s", execution_id="exec-s")
        (repo / "swap").unlink()
        (repo / "swap").mkdir()
        (repo / "swap" / "large.txt").write_bytes(b"L" * 32)
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    files = {item.path: item for item in change_set.files}
    assert files["swap"].status == "deleted"
    assert files["swap/large.txt"].status == "added"
    assert files["swap/large.txt"].oversized is True
    assert "submodule_unattributed" not in change_set.limitations
    patch = change_set.patch.decode("utf-8")
    assert "swap/large.txt" not in patch


@POSIX_ONLY
@needs_git
async def test_git_loss_makes_run_aggregate_incomplete_instead_of_raising(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        first = await recorder.begin(run_id="run-l", attempt_id="attempt-1", execution_id="exec-1")
        (repo / "first.txt").write_text("first\n", encoding="utf-8")
        await recorder.finish(first)
        git_dir = repo / ".git"
        hidden = repo / ".git.hidden"
        git_dir.rename(hidden)
        second = await recorder.begin(run_id="run-l", attempt_id="attempt-2", execution_id="exec-2")
        assert second.baseline_kind == "unavailable"
        (repo / "second.txt").write_text("second\n", encoding="utf-8")
        await recorder.finish(second)
        series = await recorder.aggregate("run-l")
    finally:
        if (repo / ".git.hidden").exists():
            (repo / ".git.hidden").rename(repo / ".git")
        await recorder.close()
    assert series.aggregate.complete is False
    assert "non_git_workspace" in series.aggregate.limitations
    assert [item.attempt_id for item in series.attempts] == ["attempt-1", "attempt-2"]


@POSIX_ONLY
@needs_git
async def test_git_loss_and_return_keeps_aggregate_incomplete_with_all_attempts(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        first = await recorder.begin(run_id="run-r", attempt_id="attempt-1", execution_id="exec-1")
        (repo / "first.txt").write_text("first\n", encoding="utf-8")
        await recorder.finish(first)
        git_dir = repo / ".git"
        hidden = repo / ".git.hidden"
        git_dir.rename(hidden)
        second = await recorder.begin(run_id="run-r", attempt_id="attempt-2", execution_id="exec-2")
        (repo / "second.txt").write_text("second\n", encoding="utf-8")
        await recorder.finish(second)
        hidden.rename(git_dir)
        third = await recorder.begin(run_id="run-r", attempt_id="attempt-3", execution_id="exec-3")
        (repo / "third.txt").write_text("third\n", encoding="utf-8")
        await recorder.finish(third)
        series = await recorder.aggregate("run-r")
    finally:
        if (repo / ".git.hidden").exists():
            (repo / ".git.hidden").rename(repo / ".git")
        await recorder.close()
    assert series.aggregate.complete is False
    assert "non_git_workspace" in series.aggregate.limitations
    assert [item.attempt_id for item in series.attempts] == ["attempt-1", "attempt-2", "attempt-3"]


@POSIX_ONLY
@needs_git
async def test_close_cleanup_failure_is_stable_and_retryable(tmp_path, monkeypatch):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    baseline = await recorder.begin(run_id="run-c", attempt_id="attempt-c", execution_id="exec-c")
    (repo / "tracked.txt").write_text("cleanup\n", encoding="utf-8")
    await recorder.finish(baseline)
    scratch = recorder._scratch
    assert scratch is not None
    original = shutil.rmtree

    def fail_cleanup(*args, **kwargs):
        raise OSError("cleanup blocked")

    monkeypatch.setattr(change_set_module.shutil, "rmtree", fail_cleanup)
    with pytest.raises(ChangeSetError) as error:
        await recorder.close()
    assert error.value.code == "change_set_cleanup_failed"
    assert scratch.exists()
    monkeypatch.setattr(change_set_module.shutil, "rmtree", original)
    await recorder.close()
    assert not scratch.exists()


@POSIX_ONLY
@needs_git
async def test_runtime_home_file_fails_with_stable_scratch_error(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime-file"
    runtime_home.write_text("not a directory", encoding="utf-8")
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    with pytest.raises(ChangeSetError) as error:
        await recorder.begin(run_id="run-h", attempt_id="attempt-h", execution_id="exec-h")
    assert error.value.code == "change_set_scratch_unsafe"


def test_git_subprocess_environment_has_fixed_path_and_private_home(tmp_path, monkeypatch):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    monkeypatch.setenv("PATH", "/tmp/evil-host-path")
    monkeypatch.setenv("HOME", "/tmp/evil-home")
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    environment = recorder._base_env()
    assert environment["PATH"] == "/usr/bin:/bin"
    assert environment["HOME"] == str(runtime_home)
    assert environment["GIT_CONFIG_NOSYSTEM"] == "1"
    assert environment["GIT_CONFIG_GLOBAL"] == os.devnull


@POSIX_ONLY
@needs_git
async def test_execution_changes_file_fails_with_stable_scratch_error(tmp_path):
    repo, _ = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    (runtime_home / "execution_changes").write_text("not a directory", encoding="utf-8")
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    with pytest.raises(ChangeSetError) as error:
        await recorder.begin(run_id="run-e", attempt_id="attempt-e", execution_id="exec-e")
    assert error.value.code == "change_set_scratch_unsafe"


@POSIX_ONLY
@needs_git
async def test_working_root_below_repository_root_uses_workspace_relative_tree(tmp_path):
    repo, _ = _repo(tmp_path)
    workspace = repo / "sub"
    workspace.mkdir()
    (workspace / "inside.txt").write_text("inside before\n", encoding="utf-8")
    _git(repo, "add", "sub/inside.txt")
    _git(repo, "commit", "-qm", "sub workspace")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(workspace, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-sub", attempt_id="attempt-sub", execution_id="exec-sub")
        (workspace / "inside.txt").write_text("inside after\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    assert {item.path for item in change_set.files} == {"inside.txt"}
    assert "sub/inside.txt" not in change_set.patch.decode("utf-8")


@POSIX_ONLY
@needs_git
async def test_patch_keeps_exact_path_with_spaces(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "space name.txt").write_text("before\n", encoding="utf-8")
    _git(repo, "add", "space name.txt")
    _git(repo, "commit", "-qm", "space path")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-space", attempt_id="attempt-space", execution_id="exec-space")
        (repo / "space name.txt").write_text("after\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    patch = change_set.patch.decode("utf-8")
    assert "diff --git a/space name.txt b/space name.txt" in patch
    assert "+after" in patch


@POSIX_ONLY
@needs_git
async def test_parent_directory_symlink_never_reads_external_content(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "d").mkdir()
    (repo / "d" / "a.txt").write_text("inside\n", encoding="utf-8")
    _git(repo, "add", "d/a.txt")
    _git(repo, "commit", "-qm", "parent directory")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.txt").write_text("SECRET_OUTSIDE\n", encoding="utf-8")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-p", attempt_id="attempt-p", execution_id="exec-p")
        shutil.rmtree(repo / "d")
        (repo / "d").symlink_to(outside, target_is_directory=True)
        with pytest.raises(ChangeSetError) as error:
            await recorder.finish(baseline)
        assert error.value.code == "change_set_symlink_unattributed"
    finally:
        await recorder.close()
    assert "SECRET_OUTSIDE" not in str(error.value)


@POSIX_ONLY
@needs_git
async def test_directory_to_file_swap_is_treated_as_deleted_children_and_added_file(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "swap").mkdir()
    (repo / "swap" / "child.txt").write_text("child before\n", encoding="utf-8")
    _git(repo, "add", "swap/child.txt")
    _git(repo, "commit", "-qm", "swap directory")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-df", attempt_id="attempt-df", execution_id="exec-df")
        shutil.rmtree(repo / "swap")
        (repo / "swap").write_text("now a file\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    files = {item.path: item for item in change_set.files}
    assert files["swap"].status == "added"
    assert files["swap/child.txt"].status == "deleted"
    applied = await asyncio.to_thread(_apply_check, repo, change_set.patch)
    assert applied.returncode == 0, applied.stderr


@POSIX_ONLY
@needs_git
async def test_patch_content_that_contains_diff_git_is_not_truncated(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "content.txt").write_text("before\n", encoding="utf-8")
    _git(repo, "add", "content.txt")
    _git(repo, "commit", "-qm", "content")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-c", attempt_id="attempt-c", execution_id="exec-c")
        (repo / "content.txt").write_text(
            "before\ndiff --git a/other.txt b/other.txt\n+not a patch header\n",
            encoding="utf-8",
        )
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    assert "diff --git a/other.txt b/other.txt" in change_set.patch.decode("utf-8")
    assert "+not a patch header" in change_set.patch.decode("utf-8")
    applied = await asyncio.to_thread(_apply_check, repo, change_set.patch)
    assert applied.returncode == 0, applied.stderr


@LINUX_ONLY
@needs_git
async def test_large_file_is_streamed_without_parent_memory_growth(tmp_path):
    import resource

    repo, _ = _repo(tmp_path)
    size = 32 * 1024 * 1024
    big = repo / "big.bin"
    with big.open("wb") as handle:
        handle.truncate(size)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home), max_file_bytes=128)
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    before_fds = len(os.listdir("/proc/self/fd"))
    try:
        baseline = await recorder.begin(run_id="run-big", attempt_id="attempt-big", execution_id="exec-big")
        after_begin = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        assert after_begin - before < 16 * 1024
        with big.open("r+b") as handle:
            handle.truncate(size + 1)
        change_set = await recorder.finish(baseline)
        assert len(os.listdir("/proc/self/fd")) <= before_fds + 2
    finally:
        await recorder.close()
    files = {item.path: item for item in change_set.files}
    assert files["big.bin"].oversized is True
    assert files["big.bin"].binary is True


@POSIX_ONLY
@needs_git
async def test_second_attempt_ignore_change_keeps_first_visible_paths_in_aggregate(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "pre.log").write_text("preexisting\n", encoding="utf-8")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        first = await recorder.begin(run_id="run-v", attempt_id="attempt-1", execution_id="exec-1")
        (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
        await recorder.finish(first)
        second = await recorder.begin(run_id="run-v", attempt_id="attempt-2", execution_id="exec-2")
        second_set = await recorder.finish(second)
        series = await recorder.aggregate("run-v")
    finally:
        await recorder.close()
    assert second_set.files == ()
    aggregate_paths = {item.path for item in series.aggregate.files}
    assert "pre.log" not in aggregate_paths
    assert ".gitignore" in aggregate_paths


@POSIX_ONLY
@needs_git
async def test_ignore_rule_add_and_revoke_never_changes_preexisting_file_facts(tmp_path, monkeypatch):
    repo, _ = _repo(tmp_path)
    (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-qm", "ignore logs")
    (repo / "pre.log").write_text("preexisting\n", encoding="utf-8")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    seen: list[str] = []
    original = recorder._open_entry

    def record_open(repository, path):
        seen.append(path)
        return original(repository, path)

    monkeypatch.setattr(recorder, "_open_entry", record_open)
    try:
        first = await recorder.begin(run_id="run-ig", attempt_id="attempt-1", execution_id="exec-1")
        (repo / ".gitignore").write_text("", encoding="utf-8")
        first_set = await recorder.finish(first)
        second = await recorder.begin(run_id="run-ig", attempt_id="attempt-2", execution_id="exec-2")
        (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
        second_set = await recorder.finish(second)
        series = await recorder.aggregate("run-ig")
    finally:
        await recorder.close()
    for change_set in (first_set, second_set, series.aggregate):
        assert "pre.log" not in {item.path for item in change_set.files}
    assert "pre.log" not in seen
    assert [item.attempt_id for item in series.attempts] == ["attempt-1", "attempt-2"]


@POSIX_ONLY
@needs_git
async def test_file_to_directory_small_child_patch_can_reverse(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "swap").write_text("small\n", encoding="utf-8")
    _git(repo, "add", "swap")
    _git(repo, "commit", "-qm", "swap file")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-fd", attempt_id="attempt-fd", execution_id="exec-fd")
        (repo / "swap").unlink()
        (repo / "swap").mkdir()
        (repo / "swap" / "child.txt").write_text("child after\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    files = {item.path: item for item in change_set.files}
    assert files["swap"].status == "deleted"
    assert files["swap/child.txt"].status == "added"
    applied = await asyncio.to_thread(_apply_check, repo, change_set.patch)
    assert applied.returncode == 0, applied.stderr


@POSIX_ONLY
@needs_git
async def test_patch_uses_lf_sections_when_content_contains_bare_cr(tmp_path):
    repo, _ = _repo(tmp_path)
    (repo / "cr.txt").write_bytes(b"before\n")
    _git(repo, "add", "cr.txt")
    _git(repo, "commit", "-qm", "cr base")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    try:
        baseline = await recorder.begin(run_id="run-cr", attempt_id="attempt-cr", execution_id="exec-cr")
        (repo / "cr.txt").write_bytes(b"before\nbare\rcr\n")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    assert b"bare\rcr" in change_set.patch
    applied = await asyncio.to_thread(_apply_check, repo, change_set.patch)
    assert applied.returncode == 0, applied.stderr


@POSIX_ONLY
@needs_git
async def test_ignored_env_dependency_and_log_content_is_never_read_or_emitted(tmp_path, monkeypatch):
    repo, _ = _repo(tmp_path)
    (repo / ".gitignore").write_text("ignored.log\n.env\nnode_modules/\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-qm", "ignore sensitive paths")
    (repo / ".env").write_text("SECRET_ENV=outside\n", encoding="utf-8")
    (repo / "ignored.log").write_text("SECRET_IGNORED_LOG\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "secret.js").write_text("SECRET_NODE_MODULES\n", encoding="utf-8")
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home))
    seen: list[str] = []
    original = recorder._open_entry

    def record_open(repository, path):
        seen.append(path)
        return original(repository, path)

    monkeypatch.setattr(recorder, "_open_entry", record_open)
    try:
        baseline = await recorder.begin(run_id="run-secret", attempt_id="attempt-secret", execution_id="exec-secret")
        (repo / ".env").write_text("SECRET_ENV=changed\n", encoding="utf-8")
        (repo / "ignored.log").write_text("SECRET_IGNORED_LOG=changed\n", encoding="utf-8")
        (repo / "node_modules" / "secret.js").write_text("SECRET_NODE_MODULES=changed\n", encoding="utf-8")
        change_set = await recorder.finish(baseline)
    finally:
        await recorder.close()
    assert not any(path in {".env", "ignored.log", "node_modules/secret.js"} for path in seen)
    rendered = change_set.patch.decode("utf-8", "replace") + repr(change_set.files)
    assert "SECRET_ENV" not in rendered
    assert "SECRET_IGNORED_LOG" not in rendered
    assert "SECRET_NODE_MODULES" not in rendered
    assert change_set.complete is False
    assert "ignored_shell_writes" in change_set.limitations


@POSIX_ONLY
@needs_git
async def test_patch_total_byte_limit_keeps_file_facts_without_partial_patch(tmp_path):
    repo, _home = _repo(tmp_path)
    runtime_home = tmp_path / "runtime"
    runtime_home.mkdir()
    recorder = ChangeSetRecorder(_scope(repo, runtime_home), max_patch_bytes=16)
    baseline = await recorder.begin(run_id="run", attempt_id="attempt", execution_id="execution")
    (repo / "tracked.txt").write_text("tracked-after-with-a-long-line\n", encoding="utf-8")
    (repo / "added.txt").write_text("added-content\n", encoding="utf-8")
    try:
        change_set = await recorder.finish(baseline)
        assert change_set.patch == b""
        assert "patch_oversized" in change_set.limitations
        assert change_set.complete is False
        assert {item.path for item in change_set.files} >= {"tracked.txt", "added.txt"}
        series = await recorder.aggregate("run")
        assert series.aggregate.patch == b""
        assert "patch_oversized" in series.aggregate.limitations
    finally:
        await recorder.close()
