from __future__ import annotations

import errno
import hashlib
import json
import logging
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from test_backup import _add_expert_history, _host_database, _make_running_run, _resign_manifest
from test_h3_spool_deletion import _workspace_expert_target
from test_host_logging import VALIDATOR

from artifacts import build_artifact_events
from backup import BackupError, backup_host_database
from db_models import ArtifactRecord, WorkspaceExpertRecord, new_id
from logging_setup import JsonFormatter, log_context
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0028
from migrations_runner import downgrade_migrations, run_migrations
from owner_backup import backup_owner_offline, restore_owner_backup
from store import WorkbenchStore


def _runtime_db(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE entries (body TEXT)")
        db.execute("INSERT INTO entries VALUES ('saved')")


def _assert_runtime_data(path: Path) -> None:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        assert db.execute("SELECT body FROM entries").fetchall() == [("saved",)]


def _run_status(database: Path, run_id: str) -> str:
    connection = sqlite3.connect(database)
    try:
        return str(connection.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0])
    finally:
        connection.close()


def test_offline_owner_backup_contains_runtime_and_excludes_secrets(tmp_path):
    fixture = _host_database(tmp_path)
    run_id = _make_running_run(fixture.store, fixture.conversation.id, "owner-backup-red-001")
    _runtime_db(fixture.runtime_home / "memory.sqlite")
    _runtime_db(fixture.runtime_home / "checkpoints.sqlite")
    artifact = fixture.runtime_home / "artifacts" / "report.txt"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("owner artifact", encoding="utf-8")
    (fixture.runtime_home / "credentials.json").write_text("do not copy", encoding="utf-8")
    (fixture.runtime_home / ".ssh").mkdir()
    (fixture.runtime_home / ".ssh" / "id_rsa").write_text("do not copy", encoding="utf-8")
    (tmp_path / "workspace" / "notes.txt").write_text("ordinary workspace", encoding="utf-8")
    try:
        result = backup_owner_offline(
            fixture.database, tmp_path / "backups", maintenance_mode=True, target_name="complete"
        )
        manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
        assert manifest["format"] == "syncore-owner-offline-backup"
        assert manifest["format_version"] == 1
        assert manifest["consistency"]["mode"] == "maintenance"
        assert manifest["coverage"]["memory"] is True
        assert manifest["coverage"]["checkpoints"] is True
        assert manifest["coverage"]["artifact_files"] is True
        assert {item["reason"] for item in manifest["exclusions"]} >= {
            "credentials_excluded",
            "ordinary_workspace_excluded",
        }
        files = {item["path"]: item for item in manifest["components"][0]["files"]}
        assert files["memory.sqlite"]["sha256"]
        assert files["checkpoints.sqlite"]["sha256"]
        assert files["artifacts/report.txt"]["size"] == len(b"owner artifact")
        assert all("credentials" not in path and ".ssh" not in path for path in files)
        excluded = {"credentials.json", "id_rsa", "notes.txt"}
        assert all(path.name not in excluded for path in result.backup_dir.rglob("*"))

        restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "restored")
        assert restored.read_only is True
        assert restored.requires_rebind is True
        assert restored.interrupted_runs == 1
        copied = restored.restore_dir / "components" / "workspaces" / fixture.runtime_id / "memory.sqlite"
        assert copied.is_file()
        connection = sqlite3.connect(f"file:{restored.database_path.as_posix()}?mode=ro", uri=True)
        try:
            assert connection.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone() == ("interrupted",)
        finally:
            connection.close()
        assert _run_status(fixture.database, run_id) == "running"
        assert (tmp_path / "workspace" / "notes.txt").read_text(encoding="utf-8") == "ordinary workspace"
    finally:
        fixture.store.engine.dispose()


@pytest.mark.parametrize("origin", ["expert", "snapshot_work", "snapshot_runtime"])
def test_restore_rejects_detached_working_roots(tmp_path, origin):
    fixture = _host_database(tmp_path)
    _add_expert_history(fixture)
    fixture.store.engine.dispose()
    old = tmp_path / "detached"
    old.mkdir()
    with closing(sqlite3.connect(fixture.database)) as db, db:
        if origin == "expert":
            db.execute("UPDATE experts SET source_workspace_id = NULL, working_root = ?", (str(old),))
        elif origin == "snapshot_work":
            db.execute("UPDATE execution_snapshots SET working_root = ?", (str(old),))
        else:
            db.execute("UPDATE execution_snapshots SET runtime_home = ?", (str(old),))
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    with pytest.raises(BackupError) as exc:
        restore_owner_backup(result.backup_dir, target_dir=old / "copy")
    assert exc.value.code == "target_invalid"
    assert not list(old.iterdir())


@pytest.mark.parametrize("change", ["rewrite", "add"])
def test_runtime_change_during_host_snapshot_aborts_publication(tmp_path, monkeypatch, change):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    artifacts = fixture.runtime_home / "artifacts"
    artifacts.mkdir()
    report = artifacts / "report.txt"
    report.write_bytes(b"original")
    connect = sqlite3.connect

    class ChangingConnection(sqlite3.Connection):
        def backup(self, target, **kwargs):
            super().backup(target, **kwargs)
            if change == "rewrite":
                report.write_bytes(b"changed during snapshot")
            else:
                (artifacts / "extra.txt").write_bytes(b"new")

    def intercept(database, *args, **kwargs):
        if str(database) == str(fixture.database):
            kwargs["factory"] = ChangingConnection
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", intercept)
    root = tmp_path / "backups"
    with pytest.raises(BackupError) as exc:
        backup_owner_offline(fixture.database, root, maintenance_mode=True)
    assert exc.value.code == "source_changed"
    assert not list(root.iterdir())


def _expert_relative_artifact(tmp_path):
    fixture = _host_database(tmp_path)
    expert = _add_expert_history(fixture)
    run, _ = fixture.store.create_run(expert.conversation_id, "expert-relative", "生成报告")
    assert run.workspace_id == fixture.workspace_id
    workspace = tmp_path / "workspace"
    report = workspace / "report.md"
    content = "专家报告"
    report.write_bytes(content.encode())
    (workspace / "private.md").write_bytes(b"unregistered")
    (event,) = build_artifact_events(workspace, expert.runtime_home, [{"path": report.name, "after": content}])
    assert event.pop("type") == "artifact"
    artifact = fixture.store.save_artifact(run, expert.expert_id, **event)
    assert artifact.root_kind == "workspace"
    assert artifact.workspace_id is None and artifact.expert_owner_id == expert.expert_id
    fixture.store.engine.dispose()

    return fixture, expert, run, artifact, report


def test_expert_relative_artifact_rejects_unrelated_snapshot(tmp_path):
    fixture, _, run, _, _ = _expert_relative_artifact(tmp_path)
    with closing(sqlite3.connect(fixture.database)) as db, db:
        db.execute("UPDATE execution_snapshots SET scope_id = ? WHERE run_id = ?", (new_id(), run.id))
    root = tmp_path / "backups"
    with pytest.raises(BackupError) as exc:
        backup_owner_offline(fixture.database, root, maintenance_mode=True)
    assert exc.value.code == "artifact_invalid"
    assert not list(root.iterdir())


def test_expert_relative_artifact_uses_attempt_working_root(tmp_path):
    fixture, expert, _, artifact, report = _expert_relative_artifact(tmp_path)
    original = report.read_bytes()
    # 当前配置可变，历史产物必须读取该 Attempt 冻结的工作根。
    current = tmp_path / "current"
    current.mkdir()
    (current / report.name).write_bytes(b"different")
    with closing(sqlite3.connect(fixture.database)) as db, db:
        db.execute("UPDATE workspaces SET root_path = ? WHERE id = ?", (str(current), fixture.workspace_id))
        db.execute("UPDATE experts SET working_root = ? WHERE id = ?", (str(current), expert.expert_id))

    root = tmp_path / "backups"
    result = backup_owner_offline(fixture.database, root, maintenance_mode=True)
    components = {(item["owner_kind"], item["owner_id"]): item for item in result.manifest["components"]}
    assert not components["workspace", fixture.workspace_id]["files"]
    component = components["expert", expert.expert_id]
    archived = "workspace_artifacts/report.md"
    assert {item["path"] for item in component["files"]} == {"artifacts/expert-report.txt", archived}
    for name, data in (("hash", b"x" * artifact.size), ("size", b"short")):
        report.write_bytes(data)
        with pytest.raises(BackupError) as exc:
            backup_owner_offline(fixture.database, root, maintenance_mode=True, target_name=name)
        assert exc.value.code == "artifact_mismatch"
        assert not (root / name).exists()

    report.parent.rename(tmp_path / "detached")
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    assert (restored.restore_dir / component["path"] / archived).read_bytes() == original


def test_home_memory_markdown_roundtrip(tmp_path):
    fixture = _host_database(tmp_path)
    expert = _add_expert_history(fixture)
    fixture.store.engine.dispose()
    home = fixture.store.data_dir / "experts" / expert.expert_id
    (home / "MEMORY.md").write_text("持久记忆", encoding="utf-8")
    (home / "private.md").write_bytes(b"unmanaged")
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    assert result.manifest["coverage"]["memory"]
    assert not result.manifest["coverage"]["checkpoints"]
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    copied = restored.restore_dir / "components" / "experts" / expert.expert_id
    assert (copied / "MEMORY.md").read_text(encoding="utf-8") == "持久记忆"
    assert not (copied / "private.md").exists()


def test_checkpoint_in_memory_database_is_covered_once(tmp_path):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    octop = fixture.runtime_home / ".octop"
    octop.mkdir()
    memory = octop / "memory.sqlite"
    _runtime_db(memory)
    with closing(sqlite3.connect(memory)) as db, db:
        db.execute("CREATE TABLE checkpoints (body TEXT)")
        db.execute("INSERT INTO checkpoints VALUES ('paused')")
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    assert result.manifest["coverage"]["checkpoints"]
    component = result.manifest["components"][0]
    assert [item["path"] for item in component["files"]] == [".octop/memory.sqlite"]
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    assert restored.coverage["checkpoints"] and restored.coverage["memory"]
    copied = restored.restore_dir / component["path"] / ".octop" / "memory.sqlite"
    _assert_runtime_data(copied)
    with closing(sqlite3.connect(f"{copied.as_uri()}?mode=ro", uri=True)) as db:
        assert db.execute("SELECT body FROM checkpoints").fetchall() == [("paused",)]


@pytest.mark.parametrize("retained", [False, True])
def test_deleted_participant_keeps_historical_spool_mapping(client, tmp_path, retained):
    store = client.app.state.store
    workspace_id = store.list_conversations()[0].workspace_id
    artifact_id = "b" * 32
    _, orphan = _workspace_expert_target(client, workspace_id, artifact_id)
    participant = orphan.parents[2]
    if retained:
        orphan.with_name(artifact_id).write_bytes(b"workspace-expert")
    else:
        shutil.rmtree(participant)
    result = backup_owner_offline(store.data_dir / "workbench.db", tmp_path / "backups", maintenance_mode=True)
    assert all(item["owner_kind"] != "workspace_expert" for item in result.manifest["components"])
    assert not list(result.backup_dir.rglob(orphan.name))
    if retained:
        shutil.rmtree(participant)
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    with restored.open_database() as db:
        assert db.execute("SELECT COUNT(*) FROM workspace_experts").fetchone() == (0,)
        assert db.execute(
            "SELECT s.runtime_id FROM artifacts a JOIN run_attempts t ON t.id = a.attempt_id "
            "JOIN execution_snapshots s ON s.id = t.execution_snapshot_id WHERE a.id = ?",
            (artifact_id,),
        ).fetchone() == (participant.name,)
    files = list(restored.restore_dir.rglob(artifact_id))
    if retained:
        assert [path.read_bytes() for path in files] == [b"workspace-expert"]
    else:
        assert not files
        assert {"reason": "participant_deleted", "artifact_id": artifact_id} in result.manifest["exclusions"]


def test_owner_backup_requires_explicit_maintenance_mode(tmp_path):
    fixture = _host_database(tmp_path)
    try:
        with pytest.raises(BackupError) as error:
            backup_owner_offline(fixture.database, tmp_path / "backups")
        assert error.value.code == "maintenance_mode_required"
        assert not (tmp_path / "backups" / "manifest.json").exists()
    finally:
        fixture.store.engine.dispose()


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        ("early_change", "source_changed"),
        ("late_change", "source_changed"),
        ("new_artifact", "source_changed"),
        ("host_commit", "source_changed"),
        ("short_read", "artifact_size_mismatch"),
        ("disk_full", "backup_io_failed"),
    ],
)
def test_failed_backup_never_publishes_a_directory(tmp_path, monkeypatch, fault, expected):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    artifacts = fixture.runtime_home / "artifacts"
    artifacts.mkdir()
    first = artifacts / "a.txt"
    first.write_bytes(b"before")
    second = artifacts / "b.txt"
    second.write_bytes(b"second")
    root = tmp_path / "backups"
    empty = fixture.runtime_home / "artifacts" / "empty"
    empty.mkdir(parents=True)
    copy = shutil.copyfileobj

    def inject(reader, writer):
        if fault == "early_change" and Path(reader.name) == first:
            second.write_bytes(b"changed")
        if Path(reader.name) != second:
            return copy(reader, writer)
        if fault == "late_change":
            first.write_bytes(b"after!")
        if fault == "new_artifact":
            (empty / "late.txt").write_bytes(b"late")
        if fault == "host_commit":
            with closing(sqlite3.connect(fixture.database)) as db, db:
                db.execute("UPDATE conversations SET title = 'changed'")
        if fault == "short_read":
            writer.write(reader.read(3))
            return
        if fault == "disk_full":
            writer.write(reader.read(1))
            raise OSError(errno.ENOSPC, "disk full")
        return copy(reader, writer)

    monkeypatch.setattr(shutil, "copyfileobj", inject)
    with pytest.raises(BackupError) as exc:
        backup_owner_offline(fixture.database, root, maintenance_mode=True, target_name="snapshot")
    assert exc.value.code == expected
    assert list(root.iterdir()) == []


def test_owner_operations_log_only_outcome_and_correlation(tmp_path, caplog, monkeypatch):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    root = tmp_path / "private-backups"
    ids = {"operation_id": "op_" + "a" * 32, "request_id": "req_" + "b" * 32, "trace_id": "c" * 32}
    # 和 Host 一样在日志发出时序列化，离开上下文后关联 ID 已被重置。
    monkeypatch.setattr(caplog.handler, "formatter", JsonFormatter())
    with caplog.at_level(logging.INFO, logger="syncore.workbench.owner_backup"), log_context(**ids):
        backup = backup_owner_offline(fixture.database, root, maintenance_mode=True)
        restore_owner_backup(backup.backup_dir, target_dir=tmp_path / "copy")
        with pytest.raises(BackupError) as exc:
            restore_owner_backup(backup.backup_dir, target_dir=tmp_path / "copy")
        assert exc.value.code == "target_exists"

        def interrupt(*args):
            raise KeyboardInterrupt("private-cancellation")

        monkeypatch.setattr("owner_backup._write_manifest", interrupt)
        with pytest.raises(KeyboardInterrupt):
            backup_owner_offline(fixture.database, root, maintenance_mode=True)
    assert list(root.iterdir()) == [backup.backup_dir]
    events = []
    for line in caplog.text.splitlines():
        if "owner_backup." not in line and "owner_restore." not in line:
            continue
        assert "private-" not in line and str(tmp_path) not in line
        payload = json.loads(line)
        VALIDATOR.validate(payload)
        assert ids.items() <= payload.items()
        events.append(payload["event"])
    assert events == [
        "owner_backup.completed",
        "owner_restore.completed",
        "owner_restore.failed",
        "owner_backup.failed",
    ]


def test_legacy_db_only_restore_reports_limits_and_reads_without_runtime(tmp_path):
    fixture = _host_database(tmp_path)
    run_id = _make_running_run(fixture.store, fixture.conversation.id, "db-only")
    fixture.store.engine.dispose()
    legacy = backup_host_database(fixture.database, tmp_path / "backups")
    fixture.runtime_home.rename(tmp_path / "unavailable")
    restored = restore_owner_backup(legacy.backup_dir, target_dir=tmp_path / "copy")
    assert restored.degraded_reason == "host_database_only"
    assert restored.coverage == {"host_database": True, "memory": False, "checkpoints": False, "artifact_files": False}
    assert restored.requires_rebind and restored.read_only
    assert not (restored.restore_dir / "components").exists()
    with restored.open_database() as db:
        assert db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone() == ("interrupted",)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM runs")
    assert not fixture.runtime_home.exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_restored_database_refuses_store_and_migration_even_after_relocation(tmp_path, legacy):
    fixture = _host_database(tmp_path)
    run_id = _make_running_run(fixture.store, fixture.conversation.id, "read-only")
    fixture.store.engine.dispose()
    if legacy:
        downgrade_migrations(f"sqlite:///{fixture.database.as_posix()}", REVISION_0028)
        backup = backup_host_database(fixture.database, tmp_path / "backups")
    else:
        backup = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    before = _fingerprint(backup.backup_dir)
    restored = restore_owner_backup(backup.backup_dir, target_dir=tmp_path / "copy")
    assert _fingerprint(backup.backup_dir) == before
    with restored.open_database() as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (FUNCTIONAL_HEAD,)
        history = _history(db)
        assert history[2][0][1] == "interrupted"
    relocated = tmp_path / "moved.db"
    shutil.copyfile(restored.database_path, relocated)
    url = f"sqlite:///{relocated.as_posix()}"
    store = WorkbenchStore(url, data_dir=tmp_path / "different-root")
    try:
        with pytest.raises(PermissionError, match="owner_restore_read_only"):
            store.create_run(fixture.conversation.id, "no-new-run", "test")
        with pytest.raises(PermissionError, match="owner_restore_read_only"):
            store.retry_run(run_id)
        with pytest.raises(PermissionError, match="owner_restore_read_only"):
            run_migrations(url, FUNCTIONAL_HEAD)
    finally:
        store.engine.dispose()
    with closing(sqlite3.connect(f"{relocated.as_uri()}?mode=ro", uri=True)) as db:
        assert _history(db) == history
    assert not list(tmp_path.glob("moved.db-*"))
    assert relocated.read_bytes() == restored.database_path.read_bytes()


def _fingerprint(root):
    return {
        path.relative_to(root): (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in root.rglob("*")
        if path.is_file()
    }


def _history(db):
    return (
        db.execute("SELECT id, status, seq FROM runs").fetchall(),
        db.execute("SELECT seq, type, attempt_id FROM run_events ORDER BY seq").fetchall(),
        db.execute("SELECT id, status, ended_at FROM run_attempts").fetchall(),
        db.execute("SELECT runtime_home FROM execution_snapshots").fetchall(),
        db.execute("SELECT attempt_id, status, ended_at FROM agent_invocations ORDER BY id").fetchall(),
    )


@pytest.mark.parametrize("offline", [False, True])
def test_restore_is_independent_and_settles_once(tmp_path, offline):
    original = tmp_path / "original"
    original.mkdir()
    fixture = _host_database(original)
    run_id = _make_running_run(fixture.store, fixture.conversation.id, "restore-isolation")
    attempt = fixture.store.active_attempt_for_run(run_id)
    fixture.store.append_event(run_id, "run.started", {}, attempt_id=attempt.id)
    fixture.store.create_invocation(
        run_id=run_id,
        attempt_id=attempt.id,
        invocation_thread_id="child",
        main_thread_id=fixture.conversation.id,
        status="running",
    )
    _runtime_db(fixture.runtime_home / "memory.sqlite")
    (original / "workspace" / "notes.txt").write_bytes(b"workspace")
    fixture.store.engine.dispose()
    backup = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    if offline:
        original.rename(tmp_path / "detached")
    before = _fingerprint(original)
    restored = restore_owner_backup(backup.backup_dir, target_dir=tmp_path / "copy")
    assert restored.interrupted_runs == 1
    assert restored.degraded_reason is None
    assert restored.coverage["memory"] and not restored.coverage["checkpoints"]
    memory = restored.restore_dir / "components" / "workspaces" / fixture.runtime_id / "memory.sqlite"
    _assert_runtime_data(memory)
    with restored.open_database() as db:
        history = _history(db)
    assert history[0] == [(run_id, "interrupted", 2)]
    assert history[1] == [(1, "run.composition_selected", attempt.id), (2, "run.started", attempt.id)]
    assert history[2][0][:2] == (attempt.id, "interrupted")
    assert history[2][0][2] is not None
    assert history[3] == [(str(fixture.runtime_home),)]
    assert len(history[4]) == 2
    assert all(row[:2] == (attempt.id, "interrupted") and row[2] is not None for row in history[4])
    with pytest.raises(PermissionError, match="owner_restore_read_only"):
        reopened = WorkbenchStore(f"sqlite:///{restored.database_path.as_posix()}", data_dir=restored.restore_dir)
        try:
            reopened.interrupt_active_runs()
        finally:
            reopened.engine.dispose()
    with restored.open_database() as db:
        assert _history(db) == history
    assert _fingerprint(original) == before
    if offline:
        assert not original.exists()
    else:
        assert _run_status(fixture.database, run_id) == "running"


def _create_link(link: Path, source: Path, *, hard: bool = False) -> None:
    kind = "硬链接" if hard else "符号链接"
    try:
        if hard:
            link.hardlink_to(source)
        else:
            link.symlink_to(source, target_is_directory=source.is_dir())
    except NotImplementedError:
        pytest.skip(f"当前平台未实现{kind}")
    except OSError as exc:
        unsupported = {errno.EPERM, errno.EACCES, errno.ENOSYS}
        unsupported.update(getattr(errno, name) for name in ("ENOTSUP", "EOPNOTSUPP") if hasattr(errno, name))
        if exc.errno not in unsupported and getattr(exc, "winerror", None) not in {1, 50, 1314}:
            raise
        pytest.skip(f"当前文件系统或权限不支持创建{kind}，错误码 {exc.errno}")


@pytest.mark.parametrize(
    "fault",
    [
        "escape",
        "windows_escape",
        "file_link",
        "directory_link",
        "target_link",
        "backup_link",
        "runtime_target",
        "data_root_target",
        "workspace_target",
        "hash",
        "size",
        "coverage",
        "short_runtime",
        "extra_link",
        "hardlink",
    ],
)
def test_restore_rejects_invalid_component_without_publishing(tmp_path, fault):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    source = fixture.runtime_home / ("checkpoints.sqlite" if fault == "short_runtime" else "memory.sqlite")
    _runtime_db(source)
    original = source.read_bytes()
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    backup = result.backup_dir
    target = tmp_path / "copy"
    home = backup / "components" / "workspaces" / fixture.runtime_id
    memory = home / source.name
    if fault in {"escape", "windows_escape"}:
        path = "../../outside" if fault == "escape" else r"C:\outside"
        _resign_manifest(backup, lambda data: data["components"][0]["files"][0].update(path=path))
    elif fault == "file_link":
        memory.unlink()
        _create_link(memory, source)
    elif fault == "extra_link":
        _create_link(home / "other", source)
    elif fault == "hardlink":
        memory.unlink()
        _create_link(memory, source, hard=True)
    elif fault == "directory_link":
        memory.unlink()
        home.rmdir()
        _create_link(home, fixture.runtime_home)
    elif fault == "target_link":
        link = tmp_path / "alias"
        _create_link(link, fixture.runtime_home)
        target = link / "copy"
    elif fault == "backup_link":
        backup = tmp_path / "alias"
        _create_link(backup, result.backup_dir)
    elif fault == "runtime_target":
        target = fixture.runtime_home / "copy"
    elif fault == "data_root_target":
        target = fixture.store.data_dir / "copy"
    elif fault == "workspace_target":
        target = tmp_path / "workspace" / "copy"
    elif fault == "short_runtime":
        # 早期备份可将截断运行库当成普通文件发布，摘要自洽也不能恢复。
        truncated = original[:12]
        memory.write_bytes(truncated)
        _resign_manifest(
            backup,
            lambda data: data["components"][0]["files"][0].update(
                size=len(truncated), sha256=hashlib.sha256(truncated).hexdigest()
            ),
        )
    elif fault == "coverage":
        _resign_manifest(backup, lambda data: data["coverage"].update(checkpoints=True))
    else:
        memory.write_bytes(b"x" * memory.stat().st_size if fault == "hash" else b"truncated")
    with pytest.raises(BackupError):
        restore_owner_backup(backup, target_dir=target)
    assert not target.exists()
    assert not (tmp_path / "outside").exists()
    assert source.read_bytes() == original


def test_shared_and_participant_files_have_distinct_owners(tmp_path):
    fixture = _host_database(tmp_path)
    expert = _add_expert_history(fixture)
    participant_id = expert.expert_id  # 跨类型允许同一 ID，不能覆盖直属 Expert 的清单。
    participant = fixture.runtime_home / "participants" / participant_id
    participant.mkdir(parents=True)
    _runtime_db(participant / "checkpoints.sqlite")
    with fixture.store.sessions.begin() as session:
        session.add(
            WorkspaceExpertRecord(
                id=participant_id,
                workspace_id=fixture.workspace_id,
                expert_id=expert.expert_id,
                runtime_home=str(participant),
            )
        )
    fixture.store.engine.dispose()
    shared = fixture.runtime_home / "shared"
    (shared / ".octop").mkdir(parents=True)
    _runtime_db(shared / ".octop" / "memory.sqlite")
    (shared / "artifacts").mkdir()
    (shared / "artifacts" / "report.txt").write_bytes(b"shared report")
    for name in (
        ".env.prod",
        "credentials.json",
        "id_ed25519",
        ".aws/config",
        "secrets.json",
        "key.pem",
        "nested/id_rsa.bak",
        "nested/SecretStore/cache/report.txt",
    ):
        for root in (shared, fixture.runtime_home):
            path = root / "artifacts" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"excluded")
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    components = {(item["owner_kind"], item["owner_id"]): item for item in result.manifest["components"]}
    assert len(components) == len(result.manifest["components"]) == 3
    workspace = components["workspace", fixture.workspace_id]
    assert {item["path"] for item in workspace["files"]} == {
        "shared/.octop/memory.sqlite",
        "shared/artifacts/report.txt",
    }
    participant_files = components["workspace_expert", participant_id]["files"]
    assert [file["path"] for file in participant_files] == ["checkpoints.sqlite"]
    expert_files = components["expert", expert.expert_id]["files"]
    assert [file["path"] for file in expert_files] == ["artifacts/expert-report.txt"]
    fixture.store.data_dir.rename(tmp_path / "detached")
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    home = restored.restore_dir / workspace["path"]
    _assert_runtime_data(home / "shared/.octop/memory.sqlite")
    assert (home / "shared/artifacts/report.txt").read_bytes() == b"shared report"
    participant_home = restored.restore_dir / components["workspace_expert", participant_id]["path"]
    expert_home = restored.restore_dir / components["expert", expert.expert_id]["path"]
    assert participant_home != expert_home
    _assert_runtime_data(participant_home / "checkpoints.sqlite")
    assert (expert_home / "artifacts/expert-report.txt").read_bytes() == b"expert historical artifact"
    assert len(list(restored.restore_dir.rglob("checkpoints.sqlite"))) == 1


@pytest.mark.parametrize("kind", ["execution_spool", "change_set_patch", "agent_home", "workspace"])
def test_registered_artifact_roundtrip_and_database_digest(tmp_path, kind):
    fixture = _host_database(tmp_path)
    run_id = _make_running_run(fixture.store, fixture.conversation.id, "registered")
    attempt = fixture.store.active_attempt_for_run(run_id)
    artifact_id = new_id()
    payload = b"managed output"
    digest = hashlib.sha256(payload).hexdigest()
    relative = {
        "execution_spool": Path(kind) / hashlib.sha256(attempt.id.encode()).hexdigest() / artifact_id,
        "change_set_patch": Path(kind) / f"{artifact_id}.patch",
        "agent_home": Path("exports/report.txt"),
        "workspace": Path("exports/report.txt"),
    }[kind]
    with fixture.store.sessions.begin() as session:
        session.add(
            ArtifactRecord(
                id=artifact_id,
                run_id=run_id,
                workspace_id=fixture.workspace_id,
                attempt_id=attempt.id,
                root_kind=kind,
                name="output",
                relative_path=relative.as_posix() if kind in {"agent_home", "workspace"} else "",
                content_type="application/octet-stream",
                size=len(payload),
                content_hash=digest,
                change_set_metadata={"patch_sha256": digest, "patch_size": len(payload)},
            )
        )
    fixture.store.engine.dispose()
    source = (tmp_path / "workspace" if kind == "workspace" else fixture.runtime_home) / relative
    source.parent.mkdir(parents=True)
    source.write_bytes(payload)
    (source.parent / new_id()).write_bytes(b"unregistered")
    root = tmp_path / "backups"
    result = backup_owner_offline(fixture.database, root, maintenance_mode=True)
    component = result.manifest["components"][0]
    archived = Path("workspace_artifacts") / relative if kind == "workspace" else relative
    assert [item["path"] for item in component["files"]] == [archived.as_posix()]
    assert not any(path.is_file() and path.read_bytes() == b"unregistered" for path in result.backup_dir.rglob("*"))
    source.write_bytes(b"x" * len(payload))
    with pytest.raises(BackupError) as exc:
        backup_owner_offline(fixture.database, root, maintenance_mode=True, target_name="changed")
    assert exc.value.code == "artifact_mismatch"
    assert not (root / "changed").exists()
    source.write_bytes(b"short")
    with pytest.raises(BackupError) as exc:
        backup_owner_offline(fixture.database, root, maintenance_mode=True, target_name="short")
    assert exc.value.code == "artifact_mismatch"
    assert not (root / "short").exists()
    source.unlink()
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    assert (restored.restore_dir / component["path"] / archived).read_bytes() == payload


@pytest.mark.parametrize("open_writer", [True, False])
def test_runtime_database_includes_committed_wal_pages(tmp_path, open_writer):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    source = fixture.runtime_home / "memory.sqlite"
    connection = sqlite3.connect(source)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE memories (body TEXT)")
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute("INSERT INTO memories VALUES ('committed')")
        connection.commit()
        if not open_writer:
            connection.close()
        result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    finally:
        connection.close()
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    memory = restored.restore_dir / result.manifest["components"][0]["path"] / "memory.sqlite"
    with closing(sqlite3.connect(f"{memory.as_uri()}?mode=ro", uri=True)) as db:
        assert db.execute("SELECT body FROM memories").fetchall() == [("committed",)]


@pytest.mark.parametrize("length", [0, 12, 16, 4096, -1])
def test_incomplete_runtime_database_never_publishes(tmp_path, length):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    path = fixture.runtime_home / "checkpoints.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE checkpoints (body TEXT)")
        db.execute("INSERT INTO checkpoints VALUES ('data')")
    path.write_bytes(path.read_bytes()[:length])
    with pytest.raises(BackupError):
        backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    assert not list((tmp_path / "backups").iterdir())


def test_restore_rejects_unsettled_attempt_on_terminal_run(tmp_path):
    fixture = _host_database(tmp_path)
    _make_running_run(fixture.store, fixture.conversation.id, "unsettled")
    fixture.store.engine.dispose()
    with closing(sqlite3.connect(fixture.database)) as db, db:
        db.execute("UPDATE runs SET status='succeeded'")
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    with pytest.raises(BackupError) as exc:
        restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    assert exc.value.code == "recovery_failed"
    assert not (tmp_path / "copy").exists()
