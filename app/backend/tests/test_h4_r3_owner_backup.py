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
from test_host_logging import VALIDATOR

from backup import BackupError, backup_host_database
from db_models import ArtifactRecord, WorkspaceExpertRecord, new_id
from logging_setup import JsonFormatter, log_context
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0028
from migrations_runner import downgrade_migrations, run_migrations
from owner_backup import backup_owner_offline, restore_owner_backup
from store import WorkbenchStore


def _run_status(database: Path, run_id: str) -> str:
    connection = sqlite3.connect(database)
    try:
        return str(connection.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0])
    finally:
        connection.close()


def test_offline_owner_backup_contains_runtime_and_excludes_secrets(tmp_path):
    fixture = _host_database(tmp_path)
    run_id = _make_running_run(fixture.store, fixture.conversation.id, "owner-backup-red-001")
    (fixture.runtime_home / "memory.sqlite").write_bytes(b"owner memory")
    (fixture.runtime_home / "checkpoints.sqlite").write_bytes(b"owner checkpoint")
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
    memory = fixture.runtime_home / "memory.sqlite"
    memory.write_bytes(b"before")
    checkpoint = fixture.runtime_home / "checkpoints.sqlite"
    checkpoint.write_bytes(b"checkpoint")
    root = tmp_path / "backups"
    empty = fixture.runtime_home / "artifacts" / "empty"
    empty.mkdir(parents=True)
    copy = shutil.copyfileobj

    def inject(reader, writer):
        if fault == "early_change" and Path(reader.name) == memory:
            checkpoint.write_bytes(b"changed")
        if Path(reader.name) != checkpoint:
            return copy(reader, writer)
        if fault == "late_change":
            memory.write_bytes(b"after!")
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
    (fixture.runtime_home / "memory.sqlite").write_bytes(b"memory")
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
    assert memory.read_bytes() == b"memory"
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
        "extra_link",
        "hardlink",
    ],
)
def test_restore_rejects_invalid_component_without_publishing(tmp_path, fault):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    source = fixture.runtime_home / "memory.sqlite"
    source.write_bytes(b"valid")
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    backup = result.backup_dir
    target = tmp_path / "copy"
    home = backup / "components" / "workspaces" / fixture.runtime_id
    memory = home / "memory.sqlite"
    if fault in {"escape", "windows_escape"}:
        path = "../../outside" if fault == "escape" else r"C:\outside"
        _resign_manifest(backup, lambda data: data["components"][0]["files"][0].update(path=path))
    elif fault == "file_link":
        memory.unlink()
        memory.symlink_to(source)
    elif fault == "extra_link":
        (home / "other").symlink_to(source)
    elif fault == "hardlink":
        memory.unlink()
        memory.hardlink_to(source)
    elif fault == "directory_link":
        memory.unlink()
        home.rmdir()
        home.symlink_to(fixture.runtime_home, target_is_directory=True)
    elif fault == "target_link":
        link = tmp_path / "alias"
        link.symlink_to(fixture.runtime_home, target_is_directory=True)
        target = link / "copy"
    elif fault == "backup_link":
        backup = tmp_path / "alias"
        backup.symlink_to(result.backup_dir, target_is_directory=True)
    elif fault == "runtime_target":
        target = fixture.runtime_home / "copy"
    elif fault == "data_root_target":
        target = fixture.store.data_dir / "copy"
    elif fault == "workspace_target":
        target = tmp_path / "workspace" / "copy"
    elif fault == "coverage":
        _resign_manifest(backup, lambda data: data["coverage"].update(checkpoints=True))
    else:
        memory.write_bytes(b"wrong" if fault == "hash" else b"truncated")
    with pytest.raises(BackupError):
        restore_owner_backup(backup, target_dir=target)
    assert not target.exists()
    assert not (tmp_path / "outside").exists()
    assert source.read_bytes() == b"valid"


def test_shared_and_participant_files_have_distinct_owners(tmp_path):
    fixture = _host_database(tmp_path)
    expert = _add_expert_history(fixture)
    participant_id = new_id()
    participant = fixture.runtime_home / "participants" / participant_id
    participant.mkdir(parents=True)
    (participant / "checkpoints.sqlite").write_bytes(b"participant checkpoint")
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
    (shared / ".octop" / "memory.sqlite").write_bytes(b"shared memory")
    (shared / "artifacts").mkdir()
    (shared / "artifacts" / "report.txt").write_bytes(b"shared report")
    for name in (".env.prod", "credentials.json", "id_ed25519", ".aws/config", "secrets.json", "key.pem"):
        for root in (shared, fixture.runtime_home):
            path = root / "artifacts" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"excluded")
    result = backup_owner_offline(fixture.database, tmp_path / "backups", maintenance_mode=True)
    components = {item["owner_id"]: item for item in result.manifest["components"]}
    workspace = components[fixture.workspace_id]
    assert {item["path"] for item in workspace["files"]} == {
        "shared/.octop/memory.sqlite",
        "shared/artifacts/report.txt",
    }
    assert components[participant_id]["owner_kind"] == "workspace_expert"
    assert [file["path"] for file in components[participant_id]["files"]] == ["checkpoints.sqlite"]
    assert components[expert.expert_id]["owner_kind"] == "expert"
    fixture.store.data_dir.rename(tmp_path / "detached")
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    home = restored.restore_dir / workspace["path"]
    assert (home / "shared/.octop/memory.sqlite").read_bytes() == b"shared memory"
    assert (home / "shared/artifacts/report.txt").read_bytes() == b"shared report"
    assert len(list(restored.restore_dir.rglob("checkpoints.sqlite"))) == 1


@pytest.mark.parametrize("kind", ["execution_spool", "change_set_patch", "agent_home"])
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
                relative_path=relative.as_posix() if kind == "agent_home" else "",
                content_type="application/octet-stream",
                size=len(payload),
                content_hash=digest,
                change_set_metadata={"patch_sha256": digest, "patch_size": len(payload)},
            )
        )
    fixture.store.engine.dispose()
    source = fixture.runtime_home / relative
    source.parent.mkdir(parents=True)
    source.write_bytes(payload)
    (source.parent / new_id()).write_bytes(b"unregistered")
    root = tmp_path / "backups"
    result = backup_owner_offline(fixture.database, root, maintenance_mode=True)
    component = result.manifest["components"][0]
    assert [item["path"] for item in component["files"]] == [relative.as_posix()]
    source.write_bytes(b"x" * len(payload))
    with pytest.raises(BackupError) as exc:
        backup_owner_offline(fixture.database, root, maintenance_mode=True, target_name="changed")
    assert exc.value.code == "artifact_mismatch"
    assert not (root / "changed").exists()
    restored = restore_owner_backup(result.backup_dir, target_dir=tmp_path / "copy")
    assert (restored.restore_dir / component["path"] / relative).read_bytes() == payload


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


def test_incomplete_runtime_database_never_publishes(tmp_path):
    fixture = _host_database(tmp_path)
    fixture.store.engine.dispose()
    path = fixture.runtime_home / "checkpoints.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE checkpoints (body TEXT)")
        db.execute("INSERT INTO checkpoints VALUES ('data')")
    path.write_bytes(path.read_bytes()[:4096])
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
