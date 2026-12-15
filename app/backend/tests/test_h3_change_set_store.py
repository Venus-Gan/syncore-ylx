from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from conftest import POSIX_ONLY

from execution.change_set_store import ChangeSetPatchRangeError, ChangeSetPatchStore

ARTIFACT_ID = "a" * 32
CONTENT = b"0123456789"


def _store(tmp_path: Path) -> tuple[ChangeSetPatchStore, Path]:
    store = ChangeSetPatchStore(tmp_path / "change_set_patch")
    store.write(ARTIFACT_ID, CONTENT)
    return store, store.root / f"{ARTIFACT_ID}.patch"


@POSIX_ONLY
def test_write_read_page_and_idempotent_delete(tmp_path: Path):
    store, path = _store(tmp_path)
    assert stat.S_IMODE(store.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.stat().st_nlink == 1
    import hashlib

    digest = hashlib.sha256(CONTENT).hexdigest()
    assert store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest) == CONTENT
    assert store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest, offset=0, limit=3) == b"012"
    assert store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest, offset=9, limit=1) == b"9"
    assert store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest, offset=10, limit=1) == b""
    with pytest.raises(ChangeSetPatchRangeError):
        store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest, offset=11, limit=1)
    store.delete(ARTIFACT_ID, size=len(CONTENT), sha256=digest)
    assert not path.exists()
    store.delete(ARTIFACT_ID, size=len(CONTENT), sha256=digest)


@POSIX_ONLY
def test_file_symlink_hardlink_and_mode_changes_fail_closed(tmp_path: Path):
    store, path = _store(tmp_path)
    import hashlib

    digest = hashlib.sha256(CONTENT).hexdigest()
    target = tmp_path / "target"
    target.write_bytes(CONTENT)
    path.unlink()
    path.symlink_to(target)
    with pytest.raises(PermissionError):
        store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest)
    with pytest.raises(PermissionError):
        store.delete(ARTIFACT_ID, size=len(CONTENT), sha256=digest)
    assert target.read_bytes() == CONTENT

    path.unlink()
    path.write_bytes(CONTENT)
    alias = tmp_path / "alias"
    os.link(path, alias)
    with pytest.raises(PermissionError):
        store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest)
    with pytest.raises(PermissionError):
        store.delete(ARTIFACT_ID)
    alias.unlink()

    path.chmod(0o644)
    with pytest.raises(PermissionError):
        store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=digest)
    with pytest.raises(PermissionError):
        store.delete(ARTIFACT_ID)


@POSIX_ONLY
def test_root_symlink_and_wrong_root_mode_fail_closed(tmp_path: Path):
    target = tmp_path / "target"
    target.mkdir()
    root = tmp_path / "change_set_patch"
    root.symlink_to(target)
    with pytest.raises(OSError):
        ChangeSetPatchStore(root).write(ARTIFACT_ID, CONTENT)

    root.unlink()
    store, _path = _store(tmp_path)
    store.root.chmod(0o755)
    with pytest.raises(PermissionError):
        store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256="0" * 64)
    with pytest.raises(PermissionError):
        store.write("b" * 32, CONTENT)


@POSIX_ONLY
def test_content_replacement_and_hash_size_mismatch_fail_closed(tmp_path: Path):
    import hashlib

    store, path = _store(tmp_path)
    original = hashlib.sha256(CONTENT).hexdigest()
    path.write_bytes(b"XXXXXXXXXX")
    with pytest.raises(PermissionError):
        store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=original)
    with pytest.raises(PermissionError):
        store.delete(ARTIFACT_ID, size=len(CONTENT), sha256=original)
    with pytest.raises(PermissionError):
        store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256=hashlib.sha256(b"XXXXXXXXXX").hexdigest() + "0")


@POSIX_ONLY
def test_ancestor_symlink_and_writable_ancestor_fail_closed(tmp_path: Path):
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(OSError):
        ChangeSetPatchStore(link / "change_set_patch").write(ARTIFACT_ID, CONTENT)

    store, path = _store(tmp_path)
    tmp_path.chmod(0o777)
    try:
        with pytest.raises(PermissionError):
            store.read_verified(ARTIFACT_ID, size=len(CONTENT), sha256="0" * 64)
        with pytest.raises(PermissionError):
            store.delete(ARTIFACT_ID)
    finally:
        tmp_path.chmod(0o700)
    assert path.exists()


@POSIX_ONLY
def test_delete_uses_open_root_fd_when_path_is_swapped(tmp_path: Path, monkeypatch):
    import hashlib

    store, path = _store(tmp_path)
    root = store.root
    moved = tmp_path / "moved-root"
    real_unlink = os.unlink
    swapped = False

    def swapping_unlink(name, *, dir_fd=None):
        nonlocal swapped
        if not swapped and name == path.name and dir_fd is not None:
            swapped = True
            os.rename(root, moved)
            root.mkdir(0o700)
            (root / path.name).write_bytes(b"replacement")
        return real_unlink(name, dir_fd=dir_fd)

    monkeypatch.setattr("execution.change_set_store.os.unlink", swapping_unlink)
    store.delete(ARTIFACT_ID, size=len(CONTENT), sha256=hashlib.sha256(CONTENT).hexdigest())
    assert swapped
    assert not (moved / path.name).exists()
    assert (root / path.name).read_bytes() == b"replacement"
