from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import authorized_client
from h2_contract_evidence import create_contract_evidence, write_acceptance_report
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite import SqliteSaver

from backup import create_migration_baseline, remove_restore
from config import Settings
from contract_gate import (
    ContractEvidence,
    ContractGateError,
    apply_contract_upgrade,
    initialize_empty_contract,
    prepare_runtime_migration,
)
from legacy_contract import (
    CLEANUP_MANIFEST,
    LegacyHomeCleanupError,
    cleanup_pending_legacy_agent_homes,
)
from main import create_app
from migration_revisions import FUNCTIONAL_HEAD
from migrations_runner import current_migration_revision, run_contract_migrations, run_migrations
from runtime_request import runtime_memory_namespace

NOW = "2026-12-09T00:00:00+00:00"


def _write_checkpoint(database: Path, thread_id: str, runtime_id: str) -> None:
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    connection = sqlite3.connect(database, check_same_thread=False)
    try:
        saver = SqliteSaver(connection)
        saver.setup()
        saver.put(
            {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
            empty_checkpoint(),
            {"source": "loop", "step": 0, "agent_id": runtime_id, "lc_agent_name": runtime_id},
            {},
        )
        connection.commit()
    finally:
        connection.close()


def _write_home(home: Path, runtime_id: str, conversation_id: str, artifact_text: str) -> None:
    home.mkdir(mode=0o700, parents=True)
    (home / "MEMORY.md").write_text(f"memory-{runtime_id}", encoding="utf-8")
    artifact = home / "artifacts" / "history.txt"
    artifact.parent.mkdir(mode=0o700)
    artifact.write_text(artifact_text, encoding="utf-8")
    namespace = runtime_memory_namespace(runtime_id)
    database = home / ".octop" / "memory.sqlite"
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute(f'CREATE TABLE "{namespace}_meta" (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        connection.execute(
            f'CREATE TABLE "{namespace}_memory_nodes" (rowid INTEGER PRIMARY KEY, content TEXT NOT NULL)'
        )
        connection.execute(f'INSERT INTO "{namespace}_meta" (key, value) VALUES (?, ?)', ("runtime_id", runtime_id))
        connection.execute(f'INSERT INTO "{namespace}_memory_nodes" (content) VALUES (?)', (f"长期记忆-{runtime_id}",))
    _write_checkpoint(database, conversation_id, runtime_id)


def _seed_pre_h2(tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "app-data"
    data_dir.mkdir(mode=0o700)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0015_reasoning_level")
    workspace_root = tmp_path / "user-workspace"
    workspace_root.mkdir()
    profiles = {
        "legacy-default": "default",
        "legacy-expert": "expert",
    }
    homes = {profile_id: data_dir / "agents" / profile_id for profile_id in profiles}
    conversations = {
        "legacy-default": "conversation-default",
        "legacy-expert": "conversation-expert",
    }
    for profile_id, conversation_id in conversations.items():
        _write_home(homes[profile_id], profile_id, conversation_id, f"artifact-{profile_id}")

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-1', '历史项目', ?, 'user', ?, ?, ?)",
            (str(workspace_root.resolve()), NOW, NOW, NOW),
        )
        for profile_id, kind in profiles.items():
            connection.execute(
                "INSERT INTO agent_profiles "
                "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
                "provider_id, thinking, runtime_revision, reasoning_level) "
                "VALUES (?, 'workspace-1', ?, ?, 'deepseek-chat', ?, ?, ?, ?, NULL, NULL, 1, NULL)",
                (profile_id, kind, f"名称-{profile_id}", f"提示词-{profile_id}", str(homes[profile_id]), NOW, NOW),
            )
        for profile_id, conversation_id in conversations.items():
            connection.execute(
                "INSERT INTO conversations (id, profile_id, title, created_at, updated_at, title_source) "
                "VALUES (?, ?, ?, ?, ?, 'auto')",
                (conversation_id, profile_id, f"会话-{profile_id}", NOW, NOW),
            )
            connection.execute(
                "INSERT INTO messages (id, conversation_id, run_id, role, content, status, created_at) "
                "VALUES (?, ?, NULL, 'user', '历史消息', 'completed', ?)",
                (f"message-{profile_id}", conversation_id, NOW),
            )
            connection.execute(
                "INSERT INTO runs "
                "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
                "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
                "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, NULL, ?, NULL, NULL, NULL, 1, '', NULL)",
                (f"run-{profile_id}", conversation_id, f"operation-{profile_id}", NOW, NOW, profile_id),
            )
            connection.execute(
                "INSERT INTO artifacts "
                "(id, profile_id, run_id, name, relative_path, content_type, size, created_at, "
                "root_kind, content_hash) "
                "VALUES (?, ?, ?, ?, 'artifacts/history.txt', 'text/plain', 1, ?, 'agent_home', NULL)",
                (f"artifact-{profile_id}", profile_id, f"run-{profile_id}", "历史产物", NOW),
            )
    return data_dir, workspace_root


def _app(data_dir: Path, workspace_root: Path, *, precontract: bool = False):
    return create_app(
        Settings(
            data_dir=data_dir,
            workspace_dir=workspace_root,
            runtime="fake",
            secret_store="file",
            stream_delay=0.001,
            h2_precontract_acceptance=precontract,
        )
    )


def _apply_with_evidence(tmp_path: Path, data_dir: Path) -> dict:
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    revision = current_migration_revision(database_url)
    if revision is None or revision < "0017_h2_rewrite_history_ownership":
        run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    backup_dir, acceptance, recovery, _backup_id = create_contract_evidence(tmp_path, database, database_url, data_dir)
    return apply_contract_upgrade(
        database_url,
        data_dir,
        ContractEvidence.from_paths(backup_dir, acceptance, recovery),
    )


def _tables(database: Path) -> set[str]:
    with sqlite3.connect(database) as connection:
        return {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_host_upgrade_acceptance_matrix_and_post_09_backup_restore(tmp_path):
    data_dir, workspace_root = _seed_pre_h2(tmp_path)
    unregistered = data_dir / "agents" / "unregistered"
    unregistered.mkdir(parents=True)
    (unregistered / "keep.txt").write_text("keep", encoding="utf-8")
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"

    # 默认启动只到 0017：有旧结构时失败关闭，不应用 0018，也不删除旧 Home。
    with pytest.raises(ContractGateError) as blocked, authorized_client(_app(data_dir, workspace_root)):
        pass
    assert blocked.value.code == "h2_contract_approval_required"
    assert "h2_contract_apply.py" in blocked.value.message
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    assert (data_dir / "agents" / "legacy-default" / "MEMORY.md").is_file()
    assert (data_dir / "agents" / "legacy-expert" / "MEMORY.md").is_file()
    assert not (data_dir / "experts").exists()
    assert not (data_dir / "workspaces" / "workspace-1" / "runtime").exists()
    assert "agent_profiles" in _tables(database)

    # 恢复副本的 pre-contract 验收：在 0017 启动应用边界，读取历史但不应用 0018。
    prepare_runtime_migration(database_url, data_dir)
    with authorized_client(_app(data_dir, workspace_root, precontract=True)) as client:
        precontract_bootstrap = client.get("/api/workbench/bootstrap")
        assert precontract_bootstrap.status_code == 200, precontract_bootstrap.text
        precontract_body = precontract_bootstrap.json()
        assert len(precontract_body["experts"]) == 1
        precontract_expert_id = precontract_body["experts"][0]["id"]
        precontract_snapshot = client.get("/api/workbench/conversations/conversation-expert/snapshot")
        assert precontract_snapshot.status_code == 200, precontract_snapshot.text
        assert precontract_snapshot.json()["owner"] == {
            "kind": "expert",
            "scope_kind": "expert",
            "scope_id": precontract_expert_id,
            "workspace_id": None,
            "expert_owner_id": precontract_expert_id,
            "name": "名称-legacy-expert",
            "model": "deepseek-chat",
            "provider_id": None,
            "thinking": None,
            "reasoning_level": None,
            "runtime_revision": 1,
        }
        assert any(message["content"] == "历史消息" for message in precontract_snapshot.json()["messages"])
        assert client.get("/api/workbench/profiles").status_code == 404
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    assert "agent_profiles" in _tables(database)
    assert (data_dir / "agents" / "legacy-expert" / "MEMORY.md").is_file()

    _apply_with_evidence(tmp_path, data_dir)
    app = _app(data_dir, workspace_root)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap")
        assert bootstrap.status_code == 200, bootstrap.text
        body = bootstrap.json()
        assert {item["id"] for item in body["conversations"]} >= {
            "conversation-default",
            "conversation-expert",
        }
        assert len(body["experts"]) == 1
        expert_id = body["experts"][0]["id"]

        for conversation_id, owner_kind in (
            ("conversation-default", "workspace"),
            ("conversation-expert", "expert"),
        ):
            snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot")
            assert snapshot.status_code == 200, snapshot.text
            payload = snapshot.json()
            assert payload["owner"]["kind"] == owner_kind
            assert any(message["content"] == "历史消息" for message in payload["messages"])
            assert payload["artifacts"]
            artifact_id = payload["artifacts"][0]["id"]
            download = client.get(f"/api/workbench/artifacts/{artifact_id}")
            assert download.status_code == 200, download.text
            assert download.content == b"artifact-legacy-default" or download.content == b"artifact-legacy-expert"

        # 普通 Workspace runtime-config 可编辑，default 不出现在 Expert 列表。
        workspace_id = body["current_workspace_id"]
        config = client.get(f"/api/workbench/workspaces/{workspace_id}/runtime-config")
        assert config.status_code == 200, config.text
        revision = config.json()["runtime_revision"]
        updated = client.patch(
            f"/api/workbench/workspaces/{workspace_id}/runtime-config",
            json={"prompt": "升级后的 Workspace 提示词", "expected_revision": revision},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["runtime_revision"] == revision + 1
        assert [item["id"] for item in client.get("/api/workbench/experts").json()] == [expert_id]

        # Expert 直属 Run 的 Snapshot 只依赖 stable source_workspace_id。
        expert_run, _ = client.app.state.store.create_run("conversation-expert", "post-09-expert-01", "直属会话")
        assert expert_run.runtime_id == expert_id
        assert expert_run.workspace_id == "workspace-1"
        client.app.state.store.set_run_status(expert_run.id, "running")
        client.app.state.store.set_run_status(expert_run.id, "succeeded")
        assert client.app.state.store.get_run(expert_run.id).status == "succeeded"
        assert expert_run.scope_kind == "expert"
        assert expert_run.scope_id == expert_id
        identity = client.app.state.store.get_runtime_identity(
            expert_run.runtime_id,
            scope_kind=expert_run.scope_kind,
            scope_id=expert_run.scope_id,
        )
        assert identity.scope_kind == "expert"
        assert identity.scope_id == expert_id
        assert identity.workspace_id == "workspace-1"
        assert identity.workspace == str(workspace_root.resolve())

        # 旧 /profiles 硬删除。
        assert client.get("/api/workbench/profiles").status_code == 404

        # 旧 Home 只删登记且安全的目录；新 Home 保留并可由备份复核。
        assert not (data_dir / "agents" / "legacy-default").exists()
        assert not (data_dir / "agents" / "legacy-expert").exists()
        assert (unregistered / "keep.txt").read_text(encoding="utf-8") == "keep"
        assert (data_dir / "workspaces" / workspace_id / "runtime" / "MEMORY.md").is_file()
        assert (data_dir / "experts" / expert_id / "MEMORY.md").is_file()
        assert not (data_dir / CLEANUP_MANIFEST).exists()

        tables = _tables(database)
        assert "agent_profiles" not in tables
        assert "legacy_profile_expert_map" not in tables
        with sqlite3.connect(database) as connection:
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(conversations)")}
            assert "profile_id" not in columns
            assert connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
            assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 3
            assert connection.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 2
            assert connection.execute(
                "SELECT source_workspace_id, working_root FROM experts WHERE id = ?", (expert_id,)
            ).fetchone() == ("workspace-1", str(workspace_root.resolve()))

        # 契约后可用现有备份 seam 完成临时恢复；不再需要旧映射表。
        result = create_migration_baseline(
            database,
            tmp_path / "backups",
            temp_parent=tmp_path / "restores",
        )
        try:
            assert "legacy_profile_expert_map" not in result.baseline["schema"]["required_table_counts"]
            assert "legacy_profile_expert_map" not in result.baseline["schema"]["tables"]
            assert result.baseline["schema"]["alembic_version"] == FUNCTIONAL_HEAD
            assert result.restore.foreign_key_violations == 0
            with sqlite3.connect(result.restore.database_path) as connection:
                assert connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
                assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 3
                assert connection.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 2
                assert connection.execute(
                    "SELECT content FROM messages WHERE content = '历史消息' LIMIT 1"
                ).fetchone() == ("历史消息",)
                assert connection.execute(
                    "SELECT runtime_id FROM runs WHERE conversation_id = 'conversation-expert' "
                    "ORDER BY created_at LIMIT 1"
                ).fetchone() == (expert_id,)
        finally:
            remove_restore(result.restore)


def test_contract_gate_rejects_missing_or_invalid_evidence_before_0018(tmp_path):
    data_dir, _workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")

    with pytest.raises(ContractGateError) as missing:
        apply_contract_upgrade(database_url, data_dir, None)
    assert missing.value.code == "h2_contract_evidence_missing"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    assert (data_dir / "agents" / "legacy-expert" / "MEMORY.md").is_file()
    assert "agent_profiles" in _tables(database)

    with pytest.raises(ContractGateError) as missing_backup:
        apply_contract_upgrade(
            database_url,
            data_dir,
            ContractEvidence.from_paths(tmp_path / "missing-backup", tmp_path / "a.json", tmp_path / "r.json"),
        )
    assert missing_backup.value.code == "h2_contract_backup_invalid"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"

    backup_dir, acceptance, recovery, backup_id = create_contract_evidence(tmp_path, database, database_url, data_dir)
    with pytest.raises(ContractGateError) as missing_acceptance:
        apply_contract_upgrade(
            database_url,
            data_dir,
            ContractEvidence.from_paths(backup_dir, tmp_path / "missing-acceptance.json", recovery),
        )
    assert missing_acceptance.value.code == "h2_contract_acceptance_missing"
    with pytest.raises(ContractGateError) as missing_recovery:
        apply_contract_upgrade(
            database_url,
            data_dir,
            ContractEvidence.from_paths(backup_dir, acceptance, tmp_path / "missing-recovery.json"),
        )
    assert missing_recovery.value.code == "h2_contract_recovery_missing"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    write_acceptance_report(acceptance, backup_id, p0=1)
    with pytest.raises(ContractGateError) as p0:
        apply_contract_upgrade(database_url, data_dir, ContractEvidence.from_paths(backup_dir, acceptance, recovery))
    assert p0.value.code == "h2_contract_acceptance_invalid"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"

    manifest_path = backup_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["backup_id"] = "tampered"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ContractGateError) as invalid:
        apply_contract_upgrade(database_url, data_dir, ContractEvidence.from_paths(backup_dir, acceptance, recovery))
    assert invalid.value.code == "h2_contract_backup_invalid"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    assert "agent_profiles" in _tables(database)


def test_pending_cleanup_is_not_retried_without_evidence(tmp_path):
    data_dir, workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    run_contract_migrations(database_url, data_dir=data_dir)
    old_home = data_dir / "agents" / "legacy-expert"
    old_home.mkdir(parents=True)
    (old_home / "MEMORY.md").write_text("pending", encoding="utf-8")
    _write_manifest(data_dir, [str(old_home)])

    with pytest.raises(ContractGateError) as no_evidence:
        apply_contract_upgrade(database_url, data_dir, None)
    assert no_evidence.value.code == "h2_contract_evidence_missing"
    assert old_home.is_dir()

    with pytest.raises(ContractGateError) as blocked, authorized_client(_app(data_dir, workspace_root)):
        pass
    assert blocked.value.code == "h2_contract_cleanup_pending"
    assert old_home.is_dir()
    assert current_migration_revision(database_url) == "0018_h2_contract_cleanup"


def test_prepare_copies_runtime_data_without_applying_0018(tmp_path):
    data_dir, _workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")

    result = prepare_runtime_migration(database_url, data_dir)

    assert result["prepared"] is True
    assert result["revision"] == "0017_h2_rewrite_history_ownership"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    assert "agent_profiles" in _tables(database)
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert'").fetchone()[0]
    assert (data_dir / "experts" / expert_id / "MEMORY.md").is_file()
    assert (data_dir / "workspaces" / "workspace-1" / "runtime" / "MEMORY.md").is_file()
    assert (data_dir / "agents" / "legacy-expert" / "MEMORY.md").is_file()


def test_cleanup_failure_keeps_manifest_and_retries_without_ddl(tmp_path, monkeypatch):
    data_dir, _workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    prepare_runtime_migration(database_url, data_dir)
    backup_dir, acceptance, recovery, _backup_id = create_contract_evidence(tmp_path, database, database_url, data_dir)
    evidence = ContractEvidence.from_paths(backup_dir, acceptance, recovery)

    def fail_cleanup(_data_dir: Path) -> list[str]:
        raise LegacyHomeCleanupError("injected cleanup failure")

    monkeypatch.setattr("migrations_runner.cleanup_pending_legacy_agent_homes", fail_cleanup)
    with pytest.raises(LegacyHomeCleanupError):
        run_contract_migrations(database_url, data_dir=data_dir)
    old_home = data_dir / "agents" / "legacy-expert"
    _write_manifest(data_dir, [str(old_home) + "/"])

    with pytest.raises(LegacyHomeCleanupError):
        apply_contract_upgrade(database_url, data_dir, evidence)
    assert current_migration_revision(database_url) == "0018_h2_contract_cleanup"
    assert old_home.is_dir()
    assert (data_dir / CLEANUP_MANIFEST).is_file()

    _write_manifest(data_dir, [str(old_home)])
    result = apply_contract_upgrade(database_url, data_dir, evidence)
    assert result["ddl_applied"] is False
    assert not old_home.exists()
    assert not (data_dir / CLEANUP_MANIFEST).exists()


def test_e0_binding_rejects_stable_table_writes_and_mapping_delete(tmp_path):
    data_dir, _workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    prepare_runtime_migration(database_url, data_dir)
    backup_dir, acceptance, recovery, _backup_id = create_contract_evidence(tmp_path, database, database_url, data_dir)
    evidence = ContractEvidence.from_paths(backup_dir, acceptance, recovery)

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO messages (id, conversation_id, run_id, role, content, status, created_at) "
            "VALUES ('post-e0-message', 'conversation-default', NULL, 'user', '写入', 'completed', ?)",
            (NOW,),
        )
        connection.commit()
    with pytest.raises(ContractGateError) as changed:
        apply_contract_upgrade(database_url, data_dir, evidence)
    assert changed.value.code == "h2_contract_current_db_changed"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"

    with sqlite3.connect(database) as connection:
        mapping = connection.execute(
            "SELECT legacy_profile_id, expert_id, source_workspace_id, legacy_agent_home, created_at "
            "FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert'"
        ).fetchone()
        assert mapping is not None
        connection.execute("DELETE FROM messages WHERE id = 'post-e0-message'")
        connection.execute("DELETE FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert'")
        connection.commit()
    with pytest.raises(ContractGateError) as deleted_mapping:
        apply_contract_upgrade(database_url, data_dir, evidence)
    assert deleted_mapping.value.code == "h2_contract_current_db_changed"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO legacy_profile_expert_map "
            "(legacy_profile_id, expert_id, source_workspace_id, legacy_agent_home, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            mapping,
        )
        connection.commit()
    result = apply_contract_upgrade(database_url, data_dir, evidence)
    assert result["ddl_applied"] is True
    assert current_migration_revision(database_url) == "0018_h2_contract_cleanup"
    assert "agent_profiles" not in _tables(database)


def test_contract_cli_prepare_is_invokable_directly(tmp_path):
    data_dir, _workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    repo_root = Path(__file__).resolve().parents[3]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "app" / "backend" / "src")
    completed = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "h2_contract_apply.py"),
            "--data-dir",
            str(data_dir),
            "--prepare",
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    payload = json.loads(completed.stdout)
    assert payload["status"] == "prepared"
    assert payload["revision"] == "0017_h2_rewrite_history_ownership"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert'").fetchone()[0]
    assert (data_dir / "experts" / expert_id / "MEMORY.md").is_file()
    assert (data_dir / "agents" / "legacy-expert" / "MEMORY.md").is_file()


def _write_manifest(data_root: Path, homes: list[str]) -> None:
    (data_root / CLEANUP_MANIFEST).write_text(
        json.dumps({"version": 1, "homes": homes}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_legacy_home_cleanup_fails_closed_for_abnormal_or_missing_paths(tmp_path):
    data_root = tmp_path / "data"
    data_root.mkdir()
    safe = data_root / "agents" / "safe"
    safe.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    for homes in (
        [str(safe), str(outside)],
        [str(safe) + "/"],
        [str(data_root / "agents" / "missing")],
    ):
        _write_manifest(data_root, homes)
        with pytest.raises(LegacyHomeCleanupError):
            cleanup_pending_legacy_agent_homes(data_root)
        assert safe.is_dir()

    link = data_root / "agents" / "linked"
    link.symlink_to(outside, target_is_directory=True)
    _write_manifest(data_root, [str(link)])
    with pytest.raises(LegacyHomeCleanupError):
        cleanup_pending_legacy_agent_homes(data_root)
    assert link.is_symlink()

    _write_manifest(data_root, [str(safe)])
    assert cleanup_pending_legacy_agent_homes(data_root) == [str(safe.resolve())]
    assert not safe.exists()
    assert not (data_root / CLEANUP_MANIFEST).exists()


def test_workspace_delete_detaches_expert_source_without_mapping(tmp_path):
    data_dir, workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    _apply_with_evidence(tmp_path, data_dir)
    app = _app(data_dir, workspace_root)
    with authorized_client(app) as client:
        second = client.post(
            "/api/workbench/workspaces",
            json={"name": "second", "root_path": str(tmp_path / "second-workspace")},
        )
        assert second.status_code == 201, second.text
        second_id = second.json()["id"]
        assert client.post(f"/api/workbench/workspaces/{second_id}/activate").status_code == 200
        assert client.post("/api/workbench/workspaces/workspace-1/archive").status_code == 200
        deleted = client.delete("/api/workbench/workspaces/workspace-1")
        assert deleted.status_code == 204, deleted.text
    with sqlite3.connect(database) as connection:
        tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        experts = connection.execute("SELECT source_workspace_id, working_root FROM experts ORDER BY id").fetchall()
    assert experts
    assert all(source is None and root == str(workspace_root.resolve()) for source, root in experts)
    assert "legacy_profile_expert_map" not in tables


def test_normal_empty_startup_stops_at_0017_and_requires_explicit_contract(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "empty-data",
        workspace_dir=tmp_path / "empty-workspace",
        runtime="fake",
        secret_store="file",
        stream_delay=0.001,
    )
    database = settings.data_dir / "workbench.db"
    database_url = settings.resolved_database_url

    with pytest.raises(ContractGateError) as blocked, authorized_client(create_app(settings)):
        pass
    assert blocked.value.code == "h2_contract_approval_required"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
    assert "agent_profiles" in _tables(database)

    # 空库也没有普通启动豁免；只能走显式空库初始化命令，不伪造 E0/E4 证据。
    initialize_empty_contract(database_url, settings.data_dir)
    with authorized_client(create_app(settings)) as client:
        assert client.get("/api/workbench/bootstrap").status_code == 200
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD


def test_precontract_startup_rejects_old_0017_missing_scope_columns(tmp_path):
    data_dir, workspace_root = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        connection.executescript(
            "DROP INDEX IF EXISTS ix_runs_scope;"
            "ALTER TABLE runs DROP COLUMN scope_id;"
            "ALTER TABLE runs DROP COLUMN scope_kind;"
        )
        connection.commit()

    with (
        pytest.raises(ContractGateError) as blocked,
        authorized_client(_app(data_dir, workspace_root, precontract=True)),
    ):
        pass
    assert blocked.value.code == "h2_precontract_schema_legacy"
    assert "pre-contract E4" in blocked.value.message
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"
