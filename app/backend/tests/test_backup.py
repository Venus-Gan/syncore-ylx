from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from backup import (
    BackupError,
    _required_tables_for_revision,
    backup_host_database,
    create_migration_baseline,
    remove_restore,
    restore_backup,
    verify_backup,
    verify_migration_baseline,
)
from db_models import (
    ConversationRecord,
    ExpertRecord,
    MemoryCommitRecord,
    WorkspaceRuntimeConfigRecord,
    new_id,
)
from migration_revisions import (
    FUNCTIONAL_HEAD,
    REVISION_0022,
    REVISION_0024,
    REVISION_0025,
)
from migrations_runner import run_contract_migrations, run_migrations
from store import WorkbenchStore


@dataclass(frozen=True)
class HostFixture:
    database: Path
    store: WorkbenchStore
    conversation: ConversationRecord
    workspace_id: str
    runtime_id: str
    runtime_home: Path

    def __iter__(self):
        # 保留既有测试的 (database, store, conversation) 解包方式。
        yield self.database
        yield self.store
        yield self.conversation


@dataclass(frozen=True)
class ExpertFixture:
    expert_id: str
    conversation_id: str
    runtime_home: Path
    run_id: str
    artifact_id: str


def _host_database(tmp_path: Path) -> HostFixture:
    """以 post-09 的 WRC/Expert 所有权路径构造 Host，不创建任何旧 Profile 行。"""
    database = tmp_path / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_contract_migrations(database_url)
    run_migrations(database_url, "head")
    store = WorkbenchStore(database_url, data_dir=tmp_path / "data")
    workspace = store.ensure_workspace(tmp_path / "workspace", "测试工作区")
    runtime_id = new_id()
    runtime_home = store.data_dir / "workspaces" / workspace.id / "runtime"
    runtime_home.mkdir(mode=0o700, parents=True)
    with store.sessions.begin() as session:
        session.add(
            WorkspaceRuntimeConfigRecord(
                id=new_id(),
                workspace_id=workspace.id,
                runtime_id=runtime_id,
                name="默认 Agent",
                model="deepseek-chat",
                prompt="",
                runtime_home=str(runtime_home),
            )
        )
        session.flush()
        conversation = ConversationRecord(
            id=new_id(),
            workspace_id=workspace.id,
            title="历史会话",
        )
        session.add(conversation)
        session.flush()
        conversation_id = conversation.id
    conversation = store.get_conversation(conversation_id)
    return HostFixture(
        database=database,
        store=store,
        conversation=conversation,
        workspace_id=workspace.id,
        runtime_id=runtime_id,
        runtime_home=runtime_home,
    )


def _make_running_run(store: WorkbenchStore, conversation_id: str, operation_id: str) -> str:
    run, _ = store.create_run(conversation_id, operation_id, "verify backup")
    store.set_run_status(run.id, "running")
    return run.id


def _resign_manifest(backup_dir: Path, mutate) -> None:
    manifest_path = backup_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutate(manifest)
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    manifest["manifest_sha256"] = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def _refresh_database_artifact(backup_dir: Path):
    def mutate(manifest):
        database_path = backup_dir / manifest["database"]["filename"]
        size = database_path.stat().st_size
        digest = hashlib.sha256(database_path.read_bytes()).hexdigest()
        manifest["database"]["size"] = size
        manifest["database"]["sha256"] = digest
        for artifact in manifest["artifacts"]:
            if artifact["kind"] == "host_db":
                artifact["size"] = size
                artifact["sha256"] = digest

    return mutate


def _read_status(database: Path, run_id: str) -> str:
    with sqlite3.connect(database) as connection:
        row = connection.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row is not None
    return str(row[0])


def test_backup_manifest_restore_and_active_run_recovery(tmp_path):
    from test_h3_shell_approval_persistence import _context, _request

    database, store, conversation = _host_database(tmp_path)
    run_id = _make_running_run(store, conversation.id, "backup-12345678")
    run = store.get_run(run_id)
    shell_context = _context(store, run)
    store.create_shell_approval(_request(shell_context), shell_context)
    try:
        result = backup_host_database(database, tmp_path / "backups")
        manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))

        assert manifest["database"]["sha256"] == result.manifest["database"]["sha256"]
        assert manifest["format_version"] == 3
        assert manifest["schema_phase"] == "h2-post-migration"
        assert manifest["database"]["schema"]["alembic_version"] == FUNCTIONAL_HEAD
        assert {"experts", "workspace_runtime_configs", "artifacts"} <= set(
            manifest["database"]["schema"]["required_table_counts"]
        )
        assert "agent_profiles" not in manifest["database"]["schema"]["required_table_counts"]
        assert manifest["database"]["schema"]["required_table_counts"]["shell_approvals"] == 1
        assert manifest["checkpoint"]["journal_mode"] == "wal"
        assert manifest["coverage"]["host_database"] is True
        assert manifest["coverage"]["octop_memory"] is False
        assert manifest["coverage"]["artifact_files"] is False
        assert "memory" in manifest["coverage"]["note"]
        assert verify_backup(result.backup_dir)["backup_id"] == result.backup_id

        restored = restore_backup(result.backup_dir, temp_parent=tmp_path / "restores")
        try:
            assert restored.integrity_check == "ok"
            assert restored.foreign_key_violations == 0
            assert restored.schema_before["missing_tables"] == []
            assert restored.run_statuses_before == {"running": 1}
            assert restored.run_statuses_after == {"interrupted": 1}
            assert restored.interrupted_runs == 1
            assert _read_status(restored.database_path, run_id) == "interrupted"
            assert _read_status(database, run_id) == "running"
            with sqlite3.connect(restored.database_path) as connection:
                shell_status = connection.execute(
                    "SELECT status FROM shell_approvals WHERE run_id = ?", (run_id,)
                ).fetchone()
            assert shell_status == ("cancelled",)
        finally:
            remove_restore(restored)
    finally:
        store.engine.dispose()


def test_repeated_backup_uses_distinct_directories(tmp_path):
    database, store, _ = _host_database(tmp_path)
    try:
        first = backup_host_database(database, tmp_path / "backups")
        second = backup_host_database(database, tmp_path / "backups")
        assert first.backup_dir != second.backup_dir
        assert verify_backup(first.backup_dir)["backup_id"] == first.backup_id
        assert verify_backup(second.backup_dir)["backup_id"] == second.backup_id
    finally:
        store.engine.dispose()


def test_existing_backup_and_restore_targets_are_not_overwritten(tmp_path):
    database, store, _ = _host_database(tmp_path)
    try:
        root = tmp_path / "backups"
        existing = root / "fixed"
        existing.mkdir(parents=True)
        marker = existing / "keep.txt"
        marker.write_text("keep", encoding="utf-8")

        with pytest.raises(BackupError) as error:
            backup_host_database(database, root, target_name="fixed")
        assert error.value.code == "target_exists"
        assert marker.read_text(encoding="utf-8") == "keep"

        result = backup_host_database(database, root)
        restore_target = tmp_path / "restore-existing"
        restore_target.mkdir()
        (restore_target / "keep.txt").write_text("keep", encoding="utf-8")
        with pytest.raises(BackupError) as restore_error:
            restore_backup(result.backup_dir, target_dir=restore_target)
        assert restore_error.value.code == "target_exists"
        assert (restore_target / "keep.txt").read_text(encoding="utf-8") == "keep"
    finally:
        store.engine.dispose()


def test_corrupt_manifest_and_database_fail_closed(tmp_path):
    database, store, _ = _host_database(tmp_path)
    try:
        result = backup_host_database(database, tmp_path / "backups")
        corrupt = tmp_path / "corrupt"
        shutil.copytree(result.backup_dir, corrupt)
        (corrupt / "host.sqlite3").write_bytes((corrupt / "host.sqlite3").read_bytes() + b"tamper")
        with pytest.raises(BackupError) as error:
            verify_backup(corrupt)
        assert error.value.code in {"artifact_size_mismatch", "artifact_hash_mismatch", "database_hash_mismatch"}

        manifest_corrupt = tmp_path / "manifest-corrupt"
        shutil.copytree(result.backup_dir, manifest_corrupt)
        manifest_path = manifest_corrupt / "manifest.json"
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        payload["created_at"] = "not-a-time"
        manifest_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(BackupError) as manifest_error:
            verify_backup(manifest_corrupt)
        assert manifest_error.value.code == "manifest_hash_mismatch"
    finally:
        store.engine.dispose()


@pytest.mark.parametrize("bad_name", ["../escape.sqlite3", r"..\\escape.sqlite3", "C:\\temp\\escape.sqlite3"])
def test_manifest_path_escape_is_rejected_cross_platform(tmp_path, bad_name):
    database, store, _ = _host_database(tmp_path)
    try:
        result = backup_host_database(database, tmp_path / "backups")
        escaped = tmp_path / "escaped"
        shutil.copytree(result.backup_dir, escaped)

        def mutate(manifest):
            manifest["database"]["filename"] = bad_name
            for artifact in manifest["artifacts"]:
                if artifact["kind"] == "host_db":
                    artifact["filename"] = bad_name

        _resign_manifest(escaped, mutate)
        with pytest.raises(BackupError) as error:
            verify_backup(escaped)
        assert error.value.code == "manifest_path_escape"
    finally:
        store.engine.dispose()


def test_sidecar_secret_files_never_enter_backup_or_report(tmp_path):
    database, store, _ = _host_database(tmp_path)
    secret_text = "SYNCORE_TEST_SECRET_DO_NOT_COPY_7f4d"
    secret_names = (
        ".env",
        "credentials.json",
        "providers.yaml",
        "providers.yaml.import-20260101T000000000000Z.bak",
        "secrets.json",
        "secrets.json.bak",
        "local-api-token",
        "private.key",
    )
    secret_directory = tmp_path / "secrets"
    secret_directory.mkdir()
    for name in secret_names:
        (secret_directory / name).write_text(secret_text, encoding="utf-8")
    (tmp_path / ".env").write_text(secret_text, encoding="utf-8")
    try:
        result = backup_host_database(database, tmp_path / "backups")
        for path in result.backup_dir.rglob("*"):
            assert path.name not in secret_names
            if path.is_file():
                content = path.read_bytes()
                assert secret_text.encode("utf-8") not in content
                assert str(secret_directory).encode("utf-8") not in content
        assert verify_backup(result.backup_dir)["coverage"]["octop_memory"] is False

        for planted_name in (
            "credentials.json",
            "secrets.json",
            "providers.yaml.import-20260101T000000000000Z.bak",
        ):
            planted = result.backup_dir / planted_name
            planted.write_text(secret_text, encoding="utf-8")
            with pytest.raises(BackupError) as error:
                verify_backup(result.backup_dir)
            assert error.value.code == "secret_artifact_found"
            planted.unlink()
    finally:
        store.engine.dispose()


def test_concurrent_writer_does_not_break_backup(tmp_path):
    database, store, conversation = _host_database(tmp_path)
    stop = threading.Event()
    writer_error: list[BaseException] = []

    def writer():
        try:
            connection = sqlite3.connect(database, timeout=5)
            try:
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA journal_mode=WAL")
                index = 0
                while not stop.is_set():
                    connection.execute(
                        "INSERT INTO messages (id, conversation_id, role, content, status, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            f"concurrent-{index:08d}",
                            conversation.id,
                            "user",
                            "concurrent write",
                            "completed",
                            "2026-12-04T00:00:00+00:00",
                        ),
                    )
                    connection.commit()
                    index += 1
                    time.sleep(0.005)
            finally:
                connection.close()
        except BaseException as exc:  # test thread must surface its own failure
            writer_error.append(exc)

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    try:
        time.sleep(0.05)
        result = backup_host_database(database, tmp_path / "backups")
        manifest = verify_backup(result.backup_dir)
        assert manifest["database"]["sha256"]
        with sqlite3.connect(result.database_path) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        stop.set()
        thread.join(timeout=5)
        store.engine.dispose()
    assert not writer_error, writer_error


def test_explicit_octop_checkpoint_is_listed_separately(tmp_path):
    database, store, _ = _host_database(tmp_path)
    checkpoint = tmp_path / "octop-checkpoint.db"
    with sqlite3.connect(checkpoint) as connection:
        connection.execute("CREATE TABLE graph_state (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO graph_state VALUES ('state-1')")
    try:
        result = backup_host_database(
            database,
            tmp_path / "backups",
            octop_checkpoint_dbs=[checkpoint],
        )
        manifest = verify_backup(result.backup_dir)
        assert manifest["coverage"]["host_database"] is True
        assert manifest["coverage"]["octop_checkpoint_databases"] == ["octop-001.sqlite3"]
        assert manifest["coverage"]["octop_memory"] is False
        assert manifest["coverage"]["artifact_files"] is False
        assert len(manifest["octop_checkpoints"]) == 1
        assert manifest["octop_checkpoints"][0]["filename"] == "octop-001.sqlite3"
        assert (result.backup_dir / "octop-001.sqlite3").is_file()

        forged = tmp_path / "forged-checkpoint-manifest"
        shutil.copytree(result.backup_dir, forged)

        def mutate(payload):
            payload["octop_checkpoints"][0]["size"] += 1

        _resign_manifest(forged, mutate)
        with pytest.raises(BackupError) as error:
            verify_backup(forged)
        assert error.value.code == "manifest_invalid"
    finally:
        store.engine.dispose()


def test_restore_copies_explicit_checkpoint_databases(tmp_path):
    fixture = _host_database(tmp_path)
    checkpoint = tmp_path / "octop-checkpoint.db"
    with sqlite3.connect(checkpoint) as connection:
        connection.execute("CREATE TABLE graph_state (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO graph_state VALUES ('state-1')")
    try:
        result = backup_host_database(
            fixture.database,
            tmp_path / "backups",
            octop_checkpoint_dbs=[checkpoint],
        )
        restored = restore_backup(result.backup_dir, temp_parent=tmp_path / "restores")
        try:
            assert len(restored.checkpoint_paths) == 1
            checkpoint_copy = restored.checkpoint_paths[0]
            assert checkpoint_copy.name == "octop-001.sqlite3"
            assert checkpoint_copy.parent == restored.restore_dir
            with sqlite3.connect(checkpoint_copy) as connection:
                assert connection.execute("SELECT id FROM graph_state").fetchall() == [("state-1",)]
                assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            remove_restore(restored)
    finally:
        fixture.store.engine.dispose()


def _add_expert_history(fixture: HostFixture) -> ExpertFixture:
    """追加一个 Expert 所有权的历史 Run/消息/Artifact，验证恢复后所有者不串。"""
    expert_id = new_id()
    expert_home = fixture.store.data_dir / "experts" / expert_id
    expert_home.mkdir(mode=0o700, parents=True)
    workspace = fixture.store.get_workspace(fixture.workspace_id)
    with fixture.store.sessions.begin() as session:
        session.add(
            ExpertRecord(
                id=expert_id,
                kind="custom",
                name="历史专家",
                prompt="",
                model="deepseek-chat",
                agent_home=str(expert_home),
                source_workspace_id=fixture.workspace_id,
                working_root=workspace.root_path,
            )
        )
        session.flush()
        conversation = ConversationRecord(
            id=new_id(),
            workspace_id=None,
            expert_owner_id=expert_id,
            title="专家历史会话",
        )
        session.add(conversation)
        session.flush()
        conversation_id = conversation.id

    run, _ = fixture.store.create_run(conversation_id, "expert-history-01", "专家历史消息")
    fixture.store.set_run_status(run.id, "running")
    run = fixture.store.set_run_status(run.id, "succeeded")
    fixture.store.complete_message(run, "专家历史助手消息")
    artifact_file = expert_home / "artifacts" / "expert-report.txt"
    artifact_file.parent.mkdir(parents=True, exist_ok=True)
    artifact_file.write_text("expert historical artifact", encoding="utf-8")
    artifact = fixture.store.save_artifact(
        run,
        expert_id,
        "expert-report.txt",
        "artifacts/expert-report.txt",
        "text/plain",
        artifact_file.stat().st_size,
        content_hash=hashlib.sha256(artifact_file.read_bytes()).hexdigest(),
    )
    return ExpertFixture(
        expert_id=expert_id,
        conversation_id=conversation_id,
        runtime_home=expert_home,
        run_id=run.id,
        artifact_id=artifact.id,
    )


def _seed_migration_history(fixture: HostFixture):
    run, _ = fixture.store.create_run(fixture.conversation.id, "baseline-history-01", "迁移前历史消息")
    fixture.store.set_run_status(run.id, "running")
    run = fixture.store.set_run_status(run.id, "succeeded")
    assistant = fixture.store.complete_message(run, "迁移前助手消息")
    a2ui = fixture.store.save_a2ui(run, "surface-1", {"type": "table", "rows": [["value"]]})
    artifact_file = fixture.runtime_home / "artifacts" / "report.txt"
    artifact_file.parent.mkdir(parents=True, exist_ok=True)
    artifact_file.write_text("historical artifact", encoding="utf-8")
    artifact = fixture.store.save_artifact(
        run,
        fixture.runtime_id,
        "report.txt",
        "artifacts/report.txt",
        "text/plain",
        artifact_file.stat().st_size,
        content_hash=hashlib.sha256(artifact_file.read_bytes()).hexdigest(),
    )
    (fixture.runtime_home / "checkpoints.sqlite").write_bytes(b"checkpoint-bytes")
    builtin = fixture.runtime_home / ".octop" / "_builtin_skills" / "generated.md"
    builtin.parent.mkdir(parents=True)
    builtin.write_text("rebuildable builtin", encoding="utf-8")
    return run, assistant, a2ui, artifact


def test_post_migration_baseline_records_new_tables_ownership_and_runtime_home(tmp_path):
    fixture = _host_database(tmp_path)
    run, assistant, a2ui, artifact = _seed_migration_history(fixture)
    checkpoint = tmp_path / "octop-checkpoint.db"
    with sqlite3.connect(checkpoint) as connection:
        connection.execute("CREATE TABLE graph_state (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO graph_state VALUES ('state-1')")
    try:
        result = create_migration_baseline(
            fixture.database,
            tmp_path / "baseline-backups",
            checkpoint_dbs=[checkpoint],
            temp_parent=tmp_path / "baseline-restores",
        )
        baseline = result.baseline
        assert baseline["schema"]["alembic_version"] == FUNCTIONAL_HEAD
        assert baseline["schema"]["missing_tables"] == []
        assert set(baseline["schema"]["required_table_counts"]) >= {
            "workspaces",
            "workspace_runtime_configs",
            "experts",
            "conversations",
            "runs",
            "messages",
            "a2ui_messages",
            "artifacts",
            "run_events",
        }
        assert "agent_profiles" not in baseline["schema"]["tables"]
        assert "legacy_profile_expert_map" not in baseline["schema"]["tables"]
        assert baseline["ownership"]["workspace_runtime_configs"]["total"] == 1
        assert baseline["ownership"]["experts"]["total"] == 0
        assert baseline["ownership"]["conversations"]["by_owner_kind"] == {"workspace": 1}
        assert baseline["ownership"]["runs"]["by_status"] == {"succeeded": 1}
        assert baseline["ownership"]["runs"]["by_runtime_kind"] == {"workspace": 1}
        assert baseline["ownership"]["artifacts"]["by_root_kind"] == {"agent_home": 1}
        assert baseline["ownership"]["artifacts"]["by_owner_kind"] == {"workspace": 1}
        mapping = {item["run_id"]: item for item in baseline["runtime_id_mapping"]}
        assert mapping[run.id]["runtime_id"] == fixture.runtime_id
        assert mapping[run.id]["runtime_kind"] == "workspace"
        assert mapping[run.id]["runtime_owner_id"] == fixture.workspace_id
        assert mapping[run.id]["conversation_owner_kind"] == "workspace"
        assert mapping[run.id]["conversation_owner_id"] == fixture.workspace_id
        homes = {item["owner_id"]: item for item in baseline["agent_homes"]}
        assert homes[fixture.runtime_id]["owner_kind"] == "workspace"
        assert homes[fixture.runtime_id]["exists"] is True
        assert homes[fixture.runtime_id]["file_count"] == 2
        assert len(homes[fixture.runtime_id]["sha256"]) == 64
        assert homes[fixture.runtime_id]["excluded_paths"] == [".octop/_builtin_skills"]
        assert baseline["checkpoint_coverage"]["explicit_databases"] == ["octop-001.sqlite3"]
        assert baseline["checkpoint_coverage"]["octop_memory"] is False
        assert baseline["checkpoint_coverage"]["artifact_files"] is False

        manifest = verify_backup(result.backup.backup_dir)
        assert manifest["format_version"] == 3
        assert manifest["schema_phase"] == "h2-post-migration"
        assert manifest["baseline"]["schema_version"] == baseline["schema"]["alembic_version"]
        assert manifest["baseline"]["required_table_counts"] == baseline["schema"]["required_table_counts"]
        assert manifest["baseline"]["runtime_id_mapping"] == baseline["runtime_id_mapping"]
        assert manifest["coverage"]["octop_checkpoint_databases"] == ["octop-001.sqlite3"]
        assert manifest["coverage"]["agent_home_files"] is False
        assert "memory" in manifest["coverage"]["note"]

        with sqlite3.connect(result.restore.database_path) as connection:
            assert connection.execute("SELECT content FROM messages WHERE id = ?", (assistant.id,)).fetchone() == (
                "迁移前助手消息",
            )
            artifact_row = connection.execute(
                "SELECT relative_path, workspace_id, expert_owner_id FROM artifacts WHERE id = ?", (artifact.id,)
            ).fetchone()
            assert artifact_row == ("artifacts/report.txt", fixture.workspace_id, None)
            assert connection.execute("SELECT run_id FROM a2ui_messages WHERE id = ?", (a2ui.id,)).fetchone() == (
                run.id,
            )
            assert connection.execute("SELECT status FROM runs WHERE id = ?", (run.id,)).fetchone() == ("succeeded",)
        assert result.restore.integrity_check == "ok"
        assert result.restore.foreign_key_violations == 0
        remove_restore(result.restore)
    finally:
        fixture.store.engine.dispose()


def test_post_migration_backup_restores_workspace_and_expert_ownership(tmp_path):
    fixture = _host_database(tmp_path)
    workspace_run, assistant, _, artifact = _seed_migration_history(fixture)
    expert = _add_expert_history(fixture)
    try:
        result = backup_host_database(fixture.database, tmp_path / "backups")
        manifest = verify_backup(result.backup_dir)
        assert manifest["format_version"] == 3
        assert manifest["database"]["schema"]["missing_tables"] == []
        assert manifest["database"]["schema"]["required_table_counts"]["experts"] == 1
        assert manifest["database"]["schema"]["required_table_counts"]["workspace_runtime_configs"] == 1
        assert manifest["baseline"]["ownership"]["experts"]["total"] == 1
        assert manifest["baseline"]["ownership"]["experts"]["by_source_workspace"] == {fixture.workspace_id: 1}
        assert manifest["baseline"]["ownership"]["conversations"]["by_owner_kind"] == {
            "expert": 1,
            "workspace": 1,
        }
        assert manifest["baseline"]["ownership"]["artifacts"]["by_owner_kind"] == {
            "expert": 1,
            "workspace": 1,
        }
        mapping = {item["run_id"]: item for item in manifest["baseline"]["runtime_id_mapping"]}
        assert mapping[workspace_run.id]["runtime_kind"] == "workspace"
        assert mapping[workspace_run.id]["runtime_owner_id"] == fixture.workspace_id
        assert mapping[expert.run_id]["runtime_kind"] == "expert"
        assert mapping[expert.run_id]["runtime_owner_id"] == expert.expert_id
        assert mapping[expert.run_id]["conversation_owner_kind"] == "expert"
        assert mapping[expert.run_id]["conversation_owner_id"] == expert.expert_id

        restored = restore_backup(result.backup_dir, temp_parent=tmp_path / "restores")
        try:
            with sqlite3.connect(restored.database_path) as connection:
                assert connection.execute("SELECT content FROM messages WHERE id = ?", (assistant.id,)).fetchone() == (
                    "迁移前助手消息",
                )
                assert connection.execute(
                    "SELECT relative_path, workspace_id, expert_owner_id FROM artifacts WHERE id = ?",
                    (artifact.id,),
                ).fetchone() == ("artifacts/report.txt", fixture.workspace_id, None)
                assert connection.execute(
                    "SELECT relative_path, workspace_id, expert_owner_id FROM artifacts WHERE id = ?",
                    (expert.artifact_id,),
                ).fetchone() == ("artifacts/expert-report.txt", None, expert.expert_id)
                assert connection.execute("SELECT runtime_id FROM runs WHERE id = ?", (expert.run_id,)).fetchone() == (
                    expert.expert_id,
                )
                assert connection.execute(
                    "SELECT workspace_id, expert_owner_id FROM conversations WHERE id = ?",
                    (expert.conversation_id,),
                ).fetchone() == (None, expert.expert_id)
            assert restored.integrity_check == "ok"
            assert restored.foreign_key_violations == 0
        finally:
            remove_restore(restored)
    finally:
        fixture.store.engine.dispose()


def test_manifest_v2_is_explicitly_incompatible(tmp_path):
    fixture = _host_database(tmp_path)
    try:
        result = backup_host_database(fixture.database, tmp_path / "backups")
        legacy = tmp_path / "legacy-v2"
        shutil.copytree(result.backup_dir, legacy)

        def mutate(manifest):
            manifest["format_version"] = 2
            manifest.pop("schema_phase", None)
            manifest["baseline"].pop("schema_phase", None)

        _resign_manifest(legacy, mutate)
        with pytest.raises(BackupError) as error:
            verify_backup(legacy)
        assert error.value.code == "legacy_backup_incompatible"
        assert "v2" in str(error.value)
    finally:
        fixture.store.engine.dispose()


def test_post_migration_baseline_fails_closed_on_runtime_home_and_forged_manifest(tmp_path):
    fixture = _host_database(tmp_path)
    _seed_migration_history(fixture)
    try:
        result = create_migration_baseline(
            fixture.database,
            tmp_path / "baseline-backups",
            temp_parent=tmp_path / "baseline-restores",
        )
        verify_migration_baseline(result.backup.backup_dir)

        (fixture.runtime_home / "artifacts" / "report.txt").write_text("tampered-artifact!!", encoding="utf-8")
        with pytest.raises(BackupError) as home_error:
            verify_migration_baseline(result.backup.backup_dir)
        assert home_error.value.code == "agent_home_hash_mismatch"

        forged = tmp_path / "forged-baseline"
        shutil.copytree(result.backup.backup_dir, forged)

        def mutate(manifest):
            manifest["baseline"]["required_table_counts"]["messages"] += 1

        _resign_manifest(forged, mutate)
        with pytest.raises(BackupError) as manifest_error:
            verify_backup(forged)
        assert manifest_error.value.code == "baseline_mismatch"

        forged_mapping = tmp_path / "forged-mapping"
        shutil.copytree(result.backup.backup_dir, forged_mapping)

        def mutate_mapping(manifest):
            manifest["baseline"]["runtime_id_mapping"][0]["runtime_id"] = "forged-runtime"

        _resign_manifest(forged_mapping, mutate_mapping)
        with pytest.raises(BackupError) as mapping_error:
            verify_backup(forged_mapping)
        assert mapping_error.value.code == "baseline_mismatch"

        remove_restore(result.restore)
    finally:
        fixture.store.engine.dispose()


def test_post_migration_baseline_rejects_missing_agent_home_and_active_run(tmp_path):
    fixture = _host_database(tmp_path)
    _seed_migration_history(fixture)
    try:
        shutil.rmtree(fixture.runtime_home)
        with pytest.raises(BackupError) as home_error:
            create_migration_baseline(
                fixture.database,
                tmp_path / "missing-home-backups",
                temp_parent=tmp_path / "missing-home-restores",
            )
        assert home_error.value.code == "agent_home_missing"

        fixture.runtime_home.mkdir(mode=0o700, parents=True)
        active, _ = fixture.store.create_run(fixture.conversation.id, "baseline-active-01", "active")
        with pytest.raises(BackupError) as active_error:
            create_migration_baseline(
                fixture.database,
                tmp_path / "active-run-backups",
                temp_parent=tmp_path / "active-run-restores",
            )
        assert active_error.value.code == "active_runs_present"
        assert not (tmp_path / "active-run-backups").exists()
        with sqlite3.connect(fixture.database) as connection:
            assert connection.execute("SELECT status FROM runs WHERE id = ?", (active.id,)).fetchone() == ("pending",)
    finally:
        fixture.store.engine.dispose()


def test_post_migration_baseline_rejects_missing_table_and_runtime_mapping(tmp_path):
    missing_case = tmp_path / "missing-table"
    missing_case.mkdir()
    fixture = _host_database(missing_case)
    try:
        with sqlite3.connect(fixture.database) as connection:
            connection.execute("DROP TABLE a2ui_messages")
            connection.commit()
        with pytest.raises(BackupError) as table_error:
            create_migration_baseline(
                fixture.database,
                missing_case / "backups",
                temp_parent=missing_case / "restores",
            )
        assert table_error.value.code == "missing_key_tables"
        assert not (missing_case / "backups").exists()
    finally:
        fixture.store.engine.dispose()

    mapping_case = tmp_path / "runtime-mapping"
    mapping_case.mkdir()
    fixture = _host_database(mapping_case)
    run, *_ = _seed_migration_history(fixture)
    try:
        with sqlite3.connect(fixture.database) as connection:
            connection.execute("UPDATE runs SET runtime_id = ? WHERE id = ?", ("missing-runtime", run.id))
            connection.commit()
        with pytest.raises(BackupError) as mapping_error:
            create_migration_baseline(
                fixture.database,
                mapping_case / "backups",
                temp_parent=mapping_case / "restores",
            )
        assert mapping_error.value.code == "runtime_mapping_missing"
        assert not (mapping_case / "backups").exists()
    finally:
        fixture.store.engine.dispose()


def test_backup_required_tables_follow_participant_and_memory_branches():
    participants_0022 = set(_required_tables_for_revision(REVISION_0022))
    assert "conversation_participants" in participants_0022
    assert "memory_commits" not in participants_0022

    memory_0024 = set(_required_tables_for_revision(REVISION_0024))
    assert "memory_commits" in memory_0024
    assert "conversation_participants" not in memory_0024

    merged_0025 = set(_required_tables_for_revision(REVISION_0025))
    assert {"memory_commits", "conversation_participants"} <= merged_0025


def test_backup_rejects_foreign_key_violation_and_missing_key_table(tmp_path):
    database, store, _ = _host_database(tmp_path)
    try:
        result = backup_host_database(database, tmp_path / "backups")

        foreign_key_copy = tmp_path / "foreign-key"
        shutil.copytree(result.backup_dir, foreign_key_copy)
        with sqlite3.connect(foreign_key_copy / "host.sqlite3") as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute(
                "INSERT INTO messages (id, conversation_id, role, content, status, created_at) "
                "VALUES ('orphan-message', 'missing-conversation', 'user', 'orphan', 'completed', "
                "'2026-12-04T00:00:00+00:00')"
            )
            connection.commit()
        _resign_manifest(foreign_key_copy, _refresh_database_artifact(foreign_key_copy))
        with pytest.raises(BackupError) as error:
            verify_backup(foreign_key_copy)
        assert error.value.code == "foreign_key_violations"

        for table in (
            "run_events",
            "workspace_runtime_configs",
            "messages",
            "conversation_participants",
        ):
            missing_table_copy = tmp_path / f"missing-{table}"
            shutil.copytree(result.backup_dir, missing_table_copy)
            with sqlite3.connect(missing_table_copy / "host.sqlite3") as connection:
                connection.execute(f'DROP TABLE "{table}"')
                connection.commit()
            _resign_manifest(missing_table_copy, _refresh_database_artifact(missing_table_copy))
            with pytest.raises(BackupError) as missing_error:
                verify_backup(missing_table_copy)
            assert missing_error.value.code == "missing_key_tables", table
    finally:
        store.engine.dispose()


def test_backup_includes_memory_commits_and_preserves_owner_and_source_chain(tmp_path):
    database, store, conversation = _host_database(tmp_path)
    content = "Workspace 长期记忆"
    commit_id = new_id()
    with store.sessions.begin() as session:
        session.add(
            MemoryCommitRecord(
                id=commit_id,
                owner_kind="workspace",
                owner_id=conversation.workspace_id,
                source_conversation_id=conversation.id,
                actor_kind="user",
                actor_id="local-user",
                content=content,
                content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
                revision=1,
                review_status="approved",
                created_at="2026-12-10T00:00:00+00:00",
            )
        )
    try:
        result = backup_host_database(database, tmp_path / "backups")
        manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
        assert "memory_commits" in manifest["database"]["schema"]["required_table_counts"]
        assert "conversation_participants" in manifest["database"]["schema"]["required_table_counts"]
        memory = manifest["baseline"]["ownership"]["memory_commits"]
        assert memory["total"] == 1
        assert memory["by_owner_kind"] == {"workspace": 1}
        assert memory["by_review_status"] == {"approved": 1}
        assert memory["deleted"] == 0

        restored = restore_backup(result.backup_dir, temp_parent=tmp_path / "restores")
        try:
            assert restored.history_counts["memory_commits"] == 1
            assert restored.history_counts["conversation_participants"] == 0
            with sqlite3.connect(restored.database_path) as connection:
                connection.row_factory = sqlite3.Row
                row = connection.execute(
                    "SELECT owner_kind, owner_id, source_conversation_id, content_hash "
                    "FROM memory_commits WHERE id = ?",
                    (commit_id,),
                ).fetchone()
            assert row["owner_kind"] == "workspace"
            assert row["owner_id"] == conversation.workspace_id
            assert row["source_conversation_id"] == conversation.id
            assert row["content_hash"] == hashlib.sha256(content.encode("utf-8")).hexdigest()
        finally:
            remove_restore(restored)
    finally:
        store.engine.dispose()
