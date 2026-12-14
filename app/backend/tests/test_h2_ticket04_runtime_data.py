from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import sqlalchemy as sa
from conftest import POSIX_ONLY, apply_contract_upgrade_for_test, authorized_client, prepare_contract_database
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite import SqliteSaver

from config import Settings
from errors import WorkbenchError
from main import create_app as raw_create_app
from migrations_runner import run_contract_migrations, run_migrations
from runtime_data_migration import migrate_runtime_data
from runtime_homes import (
    RuntimeHomeError,
    ensure_private_dir_within,
    load_journal,
    register_new_runtime_home,
)
from runtime_request import runtime_memory_namespace

NOW = "2026-12-09T00:00:00+00:00"


def prepared_app(settings: Settings):
    prepare_contract_database(settings)
    return raw_create_app(settings)


def _database(tmp_path: Path) -> tuple[Path, str, Path]:
    data_dir = tmp_path / "app-data"
    data_dir.mkdir(mode=0o700)
    path = data_dir / "workbench.db"
    return path, f"sqlite:///{path.as_posix()}", data_dir


def _insert_workspace(connection: sqlite3.Connection, workspace_id: str, root: Path) -> None:
    connection.execute(
        "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
        "VALUES (?, ?, ?, 'user', ?, ?, ?)",
        (workspace_id, root.name, str(root), NOW, NOW, NOW),
    )


def _insert_legacy_profile(
    connection: sqlite3.Connection,
    profile_id: str,
    workspace_id: str,
    *,
    kind: str,
    agent_home: Path,
) -> None:
    connection.execute(
        "INSERT INTO agent_profiles "
        "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
        "provider_id, thinking, runtime_revision, reasoning_level) "
        "VALUES (?, ?, ?, ?, 'deepseek-chat', ?, ?, ?, ?, NULL, NULL, 1, NULL)",
        (
            profile_id,
            workspace_id,
            kind,
            f"名称-{profile_id}",
            f"提示词-{profile_id}",
            str(agent_home),
            NOW,
            NOW,
        ),
    )


def _insert_conversation(connection: sqlite3.Connection, conversation_id: str, profile_id: str) -> None:
    connection.execute(
        "INSERT INTO conversations "
        "(id, profile_id, title, created_at, updated_at, title_source, archived_at) "
        "VALUES (?, ?, ?, ?, ?, 'auto', NULL)",
        (conversation_id, profile_id, f"会话-{conversation_id}", NOW, NOW),
    )


def _insert_run_with_artifact(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    conversation_id: str,
    legacy_profile_id: str,
    workspace_id: str,
    artifact_id: str,
    relative_path: str,
) -> None:
    connection.execute(
        "INSERT INTO runs "
        "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
        "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
        "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, ?, ?, NULL, NULL, NULL, 1, '', NULL)",
        (run_id, conversation_id, f"operation-{run_id}", NOW, NOW, workspace_id, legacy_profile_id),
    )
    connection.execute(
        "INSERT INTO messages (id, conversation_id, run_id, role, content, status, created_at) "
        "VALUES (?, ?, ?, 'user', ?, 'completed', ?)",
        (f"message-{run_id}", conversation_id, run_id, f"历史消息-{run_id}", NOW),
    )
    connection.execute(
        "INSERT INTO artifacts "
        "(id, profile_id, run_id, name, relative_path, content_type, size, created_at, root_kind, content_hash) "
        "VALUES (?, ?, ?, ?, ?, 'text/plain', 1, ?, 'agent_home', NULL)",
        (artifact_id, legacy_profile_id, run_id, f"{artifact_id}.txt", relative_path, NOW),
    )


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


def _write_legacy_home(
    home: Path,
    runtime_id: str,
    conversation_id: str,
    *,
    artifact_text: str,
) -> None:
    home.mkdir(mode=0o700, parents=True)
    (home / "MEMORY.md").write_text(f"memory-{runtime_id}", encoding="utf-8")
    artifact = home / "artifacts" / "history.txt"
    artifact.parent.mkdir(mode=0o700)
    artifact.write_text(artifact_text, encoding="utf-8")
    builtin = home / ".octop" / "_builtin_skills" / "SKILL.md"
    builtin.parent.mkdir(mode=0o700, parents=True)
    builtin.write_text("可重建技能，不得复制", encoding="utf-8")

    namespace = runtime_memory_namespace(runtime_id)
    database = home / ".octop" / "memory.sqlite"
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    try:
        connection.execute(f'CREATE TABLE "{namespace}_meta" (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        connection.execute(
            f'CREATE TABLE "{namespace}_memory_nodes" '
            "(rowid INTEGER PRIMARY KEY, content TEXT NOT NULL, topic TEXT NOT NULL)"
        )
        connection.execute(
            f'CREATE VIRTUAL TABLE "{namespace}_memory_fts" USING fts5('
            "content, topic, "
            f"content='{namespace}_memory_nodes', content_rowid='rowid', tokenize='unicode61')"
        )
        connection.execute(
            f'CREATE TRIGGER "{namespace}_memory_ai" AFTER INSERT ON "{namespace}_memory_nodes" '
            f'BEGIN INSERT INTO "{namespace}_memory_fts"(rowid, content, topic) '
            "VALUES (new.rowid, new.content, new.topic); END"
        )
        connection.execute(
            f'INSERT INTO "{namespace}_meta" (key, value) VALUES (?, ?)',
            ("runtime_id", runtime_id),
        )
        connection.execute(
            f'INSERT INTO "{namespace}_memory_nodes" (content, topic) VALUES (?, ?)',
            (f"长期记忆-{runtime_id}", "迁移"),
        )
        connection.commit()
    finally:
        connection.close()
    _write_checkpoint(database, conversation_id, runtime_id)


def _seed_legacy_two_workspaces(tmp_path: Path, database: Path, database_url: str) -> dict[str, Path]:
    run_migrations(database_url, "0015_reasoning_level")
    data_dir = database.parent
    first_root = tmp_path / "workspace-one"
    second_root = tmp_path / "workspace-two"
    first_root.mkdir()
    second_root.mkdir()
    old_homes = {
        "legacy-default-1": data_dir / "agents" / "legacy-default-1",
        "legacy-expert-1": data_dir / "agents" / "legacy-expert-1",
        "legacy-default-2": data_dir / "agents" / "legacy-default-2",
        "legacy-expert-2": data_dir / "agents" / "legacy-expert-2",
    }
    conversations = {
        "legacy-default-1": "conversation-default-1",
        "legacy-expert-1": "conversation-expert-1",
        "legacy-default-2": "conversation-default-2",
        "legacy-expert-2": "conversation-expert-2",
    }
    for profile_id, home in old_homes.items():
        _write_legacy_home(
            home,
            profile_id,
            conversations[profile_id],
            artifact_text=f"artifact-{profile_id}",
        )
    # 第二个 Expert 额外复制一份独立 checkpoints.sqlite，覆盖双库读取路径。
    _write_checkpoint(
        old_homes["legacy-expert-2"] / ".octop" / "checkpoints.sqlite",
        "conversation-expert-2",
        "legacy-expert-2",
    )
    with sqlite3.connect(database) as connection:
        _insert_workspace(connection, "workspace-1", first_root)
        _insert_workspace(connection, "workspace-2", second_root)
        for workspace_id, profile_id in (
            ("workspace-1", "legacy-default-1"),
            ("workspace-1", "legacy-expert-1"),
            ("workspace-2", "legacy-default-2"),
            ("workspace-2", "legacy-expert-2"),
        ):
            _insert_legacy_profile(
                connection,
                profile_id,
                workspace_id,
                kind="default" if "default" in profile_id else "expert",
                agent_home=old_homes[profile_id],
            )
        _insert_conversation(connection, "conversation-default-1", "legacy-default-1")
        _insert_conversation(connection, "conversation-expert-1", "legacy-expert-1")
        _insert_conversation(connection, "conversation-expert-2", "legacy-expert-2")
        _insert_conversation(connection, "conversation-default-2", "legacy-default-2")
        _insert_run_with_artifact(
            connection,
            run_id="run-default-1",
            conversation_id="conversation-default-1",
            legacy_profile_id="legacy-default-1",
            workspace_id="workspace-1",
            artifact_id="artifact-default-1",
            relative_path="artifacts/history.txt",
        )
        _insert_run_with_artifact(
            connection,
            run_id="run-expert-1",
            conversation_id="conversation-expert-1",
            legacy_profile_id="legacy-expert-1",
            workspace_id="workspace-1",
            artifact_id="artifact-expert-1",
            relative_path="artifacts/history.txt",
        )
        _insert_run_with_artifact(
            connection,
            run_id="run-expert-2",
            conversation_id="conversation-expert-2",
            legacy_profile_id="legacy-expert-2",
            workspace_id="workspace-2",
            artifact_id="artifact-expert-2",
            relative_path="artifacts/history.txt",
        )
        _insert_run_with_artifact(
            connection,
            run_id="run-default-2",
            conversation_id="conversation-default-2",
            legacy_profile_id="legacy-default-2",
            workspace_id="workspace-2",
            artifact_id="artifact-default-2",
            relative_path="artifacts/history.txt",
        )
    return old_homes


def _tree_digest(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not root.exists():
        return result
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink() and path.suffix not in {".wal", ".shm", "-journal"}:
            if path.name.endswith(("-wal", "-shm", "-journal")):
                continue
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _settings(tmp_path: Path, data_dir: Path) -> Settings:
    return Settings(
        data_dir=data_dir,
        workspace_dir=tmp_path / "workspace-one",
        runtime="fake",
        secret_store="file",
        stream_delay=0.001,
    )


def _wait_terminal(client, run_id: str) -> dict:
    for _ in range(300):
        response = client.get(f"/api/workbench/runs/{run_id}")
        assert response.status_code == 200, response.text
        payload = response.json()
        if payload["status"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return payload
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} 未进入终态")


def _mapped_rows(database: Path, namespace: str, table: str) -> list[tuple]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        return list(connection.execute(f'SELECT * FROM "{namespace}_{table}" ORDER BY rowid'))
    finally:
        connection.close()


def _table_names(database: Path) -> set[str]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        return {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        connection.close()


@POSIX_ONLY
def test_host_startup_copies_homes_remaps_memory_and_keeps_default_namespace(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    old_homes = _seed_legacy_two_workspaces(tmp_path, database, database_url)
    # 最后一个迁移本身只改 DB；真正的文件复制由 04 的受控步骤完成。
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        expert_home = Path(
            connection.execute("SELECT agent_home FROM experts WHERE id = ?", (expert_id,)).fetchone()[0]
        )
        default_runtime_id, default_home = connection.execute(
            "SELECT runtime_id, runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()
        assert expert_home == data_dir / "experts" / expert_id
        assert default_runtime_id == "legacy-default-1"
        assert Path(default_home) == old_homes["legacy-default-1"]

    apply_contract_upgrade_for_test(database_url, data_dir)
    app = prepared_app(_settings(tmp_path, data_dir))
    with authorized_client(app) as client:
        artifact = client.get("/api/workbench/artifacts/artifact-expert-1")
        assert artifact.status_code == 200, artifact.text
        assert artifact.text == "artifact-legacy-expert-1"

        for run_id in ("run-default-1", "run-expert-1", "run-expert-2", "run-default-2"):
            run = client.get(f"/api/workbench/runs/{run_id}")
            assert run.status_code == 200, run.text
            assert run.json()["status"] == "succeeded"

        # 普通 Workspace 与 Expert 直属都继续一轮，证明新 Home 被运行路径采用。
        for conversation_id in (
            "conversation-default-1",
            "conversation-default-2",
            "conversation-expert-1",
            "conversation-expert-2",
        ):
            created = client.post(
                f"/api/workbench/conversations/{conversation_id}/runs",
                json={"operation_id": f"continue-{conversation_id}", "message": "继续历史会话"},
            )
            assert created.status_code == 202, created.text
            assert _wait_terminal(client, created.json()["run"]["id"])["status"] == "succeeded"

    assert not (expert_home / ".octop" / "_builtin_skills").exists()
    assert (expert_home / "MEMORY.md").read_text(encoding="utf-8") == "memory-legacy-expert-1"
    assert (expert_home / "artifacts" / "history.txt").read_text(encoding="utf-8") == ("artifact-legacy-expert-1")
    assert (expert_home.stat().st_mode & 0o777) == 0o700

    new_namespace = runtime_memory_namespace(expert_id)
    old_namespace = runtime_memory_namespace("legacy-expert-1")
    memory = expert_home / ".octop" / "memory.sqlite"
    assert _mapped_rows(memory, new_namespace, "meta") == [("runtime_id", "legacy-expert-1")]
    assert _mapped_rows(memory, new_namespace, "memory_nodes")[0][1] == "长期记忆-legacy-expert-1"
    with sqlite3.connect(f"file:{memory}?mode=ro", uri=True) as connection:
        names = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert f"{old_namespace}_meta" not in names
        assert f"{new_namespace}_meta" in names
        assert f"{new_namespace}_memory_fts" in names
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        checkpoint = connection.execute("SELECT thread_id, metadata FROM checkpoints").fetchone()
        assert checkpoint[0] == "conversation-expert-1"
        metadata = json.loads(checkpoint[1])
        assert metadata["agent_id"] == expert_id
        assert metadata["lc_agent_name"] == expert_id
        assert (
            connection.execute(
                f'SELECT rowid FROM "{new_namespace}_memory_fts" WHERE "{new_namespace}_memory_fts" MATCH ?',
                ("legacy",),
            ).fetchone()
            is not None
        )

    # 不用 FakeRuntime 自证恢复：用 LangGraph 真实 SqliteSaver 解析新 Home 的 checkpoint。
    parsed = sqlite3.connect(memory)
    try:
        checkpoint_tuple = SqliteSaver(parsed).get_tuple(
            {"configurable": {"thread_id": "conversation-expert-1", "checkpoint_ns": ""}}
        )
    finally:
        parsed.close()
    assert checkpoint_tuple is not None
    assert checkpoint_tuple.metadata["agent_id"] == expert_id

    with sqlite3.connect(database) as connection:
        expert_two_home = (
            data_dir
            / "experts"
            / connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-2'").fetchone()[0]
        )
    parsed = sqlite3.connect(expert_two_home / ".octop" / "checkpoints.sqlite")
    try:
        checkpoint_tuple = SqliteSaver(parsed).get_tuple(
            {"configurable": {"thread_id": "conversation-expert-2", "checkpoint_ns": ""}}
        )
    finally:
        parsed.close()
    assert checkpoint_tuple is not None

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_id, runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (
            "legacy-default-1",
            str(data_dir / "workspaces" / "workspace-1" / "runtime"),
        )
    default_home = data_dir / "workspaces" / "workspace-1" / "runtime"
    assert default_home.is_dir()
    assert (default_home / "artifacts" / "history.txt").read_text(encoding="utf-8") == ("artifact-legacy-default-1")
    default_namespace = runtime_memory_namespace("legacy-default-1")
    assert _mapped_rows(default_home / ".octop" / "memory.sqlite", default_namespace, "meta") == [
        ("runtime_id", "legacy-default-1")
    ]

    # 09 验收完成后旧 Home 才删除；新 Home 已承接历史文件。
    assert all(not path.exists() for path in old_homes.values())


@POSIX_ONLY
def test_repeat_startup_is_idempotent_and_verifies_existing_targets(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    old_homes = _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
    expert_home = data_dir / "experts" / expert_id

    apply_contract_upgrade_for_test(database_url, data_dir)
    with authorized_client(prepared_app(_settings(tmp_path, data_dir))) as client:
        assert client.get("/api/workbench/artifacts/artifact-expert-1").status_code == 200
    first = _tree_digest(expert_home)
    journal = data_dir / ".h2-runtime-migration" / "journal.json"
    first_journal = json.loads(journal.read_text(encoding="utf-8"))

    with authorized_client(prepared_app(_settings(tmp_path, data_dir))) as client:
        assert client.get("/api/workbench/artifacts/artifact-expert-1").status_code == 200
    assert _tree_digest(expert_home) == first
    assert json.loads(journal.read_text(encoding="utf-8"))["targets"] == first_journal["targets"]
    assert journal.stat().st_mode & 0o077 == 0
    for path in old_homes.values():
        assert not path.exists()


def test_repeat_startup_accepts_runtime_writes_in_new_home(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
    expert_home = data_dir / "experts" / expert_id
    apply_contract_upgrade_for_test(database_url, data_dir)
    with authorized_client(prepared_app(_settings(tmp_path, data_dir))):
        pass

    namespace = runtime_memory_namespace(expert_id)
    with sqlite3.connect(expert_home / ".octop" / "memory.sqlite") as connection:
        connection.execute(
            f'INSERT INTO "{namespace}_meta" (key, value) VALUES (?, ?)',
            ("post_migration", "runtime-write"),
        )
        connection.commit()

    # 新 Home 已被真实运行写入后，重复启动不得因 copy-time hash 变化而失败或重复制。
    with authorized_client(prepared_app(_settings(tmp_path, data_dir))):
        pass
    assert _mapped_rows(expert_home / ".octop" / "memory.sqlite", namespace, "meta") == [
        ("runtime_id", "legacy-expert-1"),
        ("post_migration", "runtime-write"),
    ]


def test_copy_failure_leaves_old_home_and_database_pointer_unchanged(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    old_homes = _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]
    (old_homes["legacy-expert-1"] / "artifacts" / "history.txt").unlink()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (old_homes["legacy-expert-1"] / "artifacts" / "history.txt").symlink_to(outside)

    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError, match="h2_runtime_migration"):
            migrate_runtime_data(engine, data_dir)
    finally:
        engine.dispose()

    assert not (data_dir / "experts" / expert_id).exists()
    assert (old_homes["legacy-expert-1"] / "artifacts" / "history.txt").is_symlink()
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)
        assert connection.execute("SELECT agent_home FROM experts WHERE id = ?", (expert_id,)).fetchone() == (
            str(data_dir / "experts" / expert_id),
        )
    assert not (data_dir / "workspaces" / "workspace-1" / "runtime").exists()


def test_checkpoint_thread_from_another_scope_fails_closed(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    old_homes = _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]
    with sqlite3.connect(old_homes["legacy-expert-1"] / ".octop" / "memory.sqlite") as connection:
        connection.execute("UPDATE checkpoints SET thread_id = 'conversation-default-1'")
        connection.commit()

    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError, match="checkpoint thread conversation-default-1"):
            migrate_runtime_data(engine, data_dir)
    finally:
        engine.dispose()

    assert not (data_dir / "experts" / expert_id).exists()
    assert not (data_dir / "workspaces" / "workspace-1" / "runtime").exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)


def test_expert_and_workspace_homes_are_isolated(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_one = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        expert_two = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-2'").fetchone()[0]
    apply_contract_upgrade_for_test(database_url, data_dir)
    with authorized_client(prepared_app(_settings(tmp_path, data_dir))):
        pass

    namespaces = {
        "expert-1": runtime_memory_namespace(expert_one),
        "expert-2": runtime_memory_namespace(expert_two),
        "workspace-1": runtime_memory_namespace("legacy-default-1"),
        "workspace-2": runtime_memory_namespace("legacy-default-2"),
    }
    assert len(set(namespaces.values())) == 4
    homes = {
        "expert-1": data_dir / "experts" / expert_one,
        "expert-2": data_dir / "experts" / expert_two,
        "workspace-1": data_dir / "workspaces" / "workspace-1" / "runtime",
        "workspace-2": data_dir / "workspaces" / "workspace-2" / "runtime",
    }
    for key, home in homes.items():
        for other_key, namespace in namespaces.items():
            present = any(
                (home / ".octop" / filename).exists()
                and f"{namespace}_meta" in _table_names(home / ".octop" / filename)
                for filename in ("memory.sqlite", "checkpoints.sqlite")
            )
            assert not (present and key != other_key), f"{key} 不应包含 {other_key} 的 namespace"
        assert (home / ".octop" / "memory.sqlite").exists() or (home / ".octop" / "checkpoints.sqlite").exists()


def test_copy_corruption_before_commit_fails_closed(tmp_path, monkeypatch):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]

    original_copy = shutil.copy2

    def corrupt_copy(source, destination, *args, **kwargs):
        result = original_copy(source, destination, *args, **kwargs)
        Path(destination).write_text("corrupted-during-copy", encoding="utf-8")
        return result

    monkeypatch.setattr("runtime_data_migration.shutil.copy2", corrupt_copy)
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError) as copied:
            migrate_runtime_data(engine, data_dir)
        assert copied.value.code == "runtime_data_copy_mismatch"
    finally:
        engine.dispose()
    assert not (data_dir / "experts" / expert_id).exists()
    assert not (data_dir / "workspaces" / "workspace-1" / "runtime").exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)


def test_existing_target_without_journal_must_match_source_exactly(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]
    target = data_dir / "experts" / expert_id
    target.mkdir(mode=0o700, parents=True)
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError) as first_mismatch:
            migrate_runtime_data(engine, data_dir)
        assert first_mismatch.value.code == "runtime_data_target_mismatch"
        (target / "MEMORY.md").write_text("partial-and-wrong", encoding="utf-8")
        with pytest.raises(RuntimeError) as second_mismatch:
            migrate_runtime_data(engine, data_dir)
        assert second_mismatch.value.code == "runtime_data_target_mismatch"
    finally:
        engine.dispose()
    assert (target / "MEMORY.md").read_text(encoding="utf-8") == "partial-and-wrong"
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)


def test_existing_target_without_journal_is_adopted_only_when_identical(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
    engine = sa.create_engine(database_url)
    try:
        migrate_runtime_data(engine, data_dir)
        journal = data_dir / ".h2-runtime-migration" / "journal.json"
        journal.unlink()
        migrate_runtime_data(engine, data_dir)
    finally:
        engine.dispose()
    assert (data_dir / "experts" / expert_id / "MEMORY.md").read_text(encoding="utf-8") == ("memory-legacy-expert-1")
    assert journal.is_file()


def test_symlink_in_journaled_target_fails_closed(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
    expert_home = data_dir / "experts" / expert_id
    engine = sa.create_engine(database_url)
    try:
        migrate_runtime_data(engine, data_dir)
        outside = tmp_path / "outside-journaled"
        outside.mkdir()
        (expert_home / "escape").symlink_to(outside, target_is_directory=True)
        with pytest.raises(RuntimeError) as symlink:
            migrate_runtime_data(engine, data_dir)
        assert symlink.value.code in {
            "runtime_data_symlink",
            "runtime_data_migration_failed",
            "runtime_home_symlink",
            "runtime_home_invalid",
        }
    finally:
        engine.dispose()


def test_corrupted_target_after_copy_fails_closed(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
    expert_home = data_dir / "experts" / expert_id
    engine = sa.create_engine(database_url)
    try:
        migrate_runtime_data(engine, data_dir)
        (expert_home / "MEMORY.md").write_text("tampered-after-copy", encoding="utf-8")
        with pytest.raises(RuntimeError) as tampered:
            migrate_runtime_data(engine, data_dir)
        assert tampered.value.code == "runtime_data_target_mismatch"
    finally:
        engine.dispose()


def test_missing_legacy_home_fails_without_creating_target(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    old_homes = _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]
    shutil.rmtree(old_homes["legacy-expert-1"])
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError) as missing_home:
            migrate_runtime_data(engine, data_dir)
        assert missing_home.value.code == "runtime_data_source_missing"
    finally:
        engine.dispose()
    assert not (data_dir / "experts" / expert_id).exists()
    assert not (data_dir / "workspaces" / "workspace-1" / "runtime").exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)


def test_missing_required_memory_or_checkpoint_fails_closed(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    old_homes = _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]
    memory = old_homes["legacy-expert-1"] / ".octop" / "memory.sqlite"
    memory.unlink()
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError) as missing_memory:
            migrate_runtime_data(engine, data_dir)
        assert missing_memory.value.code == "runtime_data_memory_missing"
        with sqlite3.connect(memory) as connection:
            connection.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
            connection.commit()
        with pytest.raises(RuntimeError) as missing_checkpoint:
            migrate_runtime_data(engine, data_dir)
        assert missing_checkpoint.value.code == "runtime_data_checkpoint_missing"
    finally:
        engine.dispose()
    assert not (data_dir / "experts" / expert_id).exists()
    assert not (data_dir / "workspaces" / "workspace-1" / "runtime").exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)


def test_legacy_checkpoint_namespace_fails_closed(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    old_homes = _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]
    old_namespace = runtime_memory_namespace("legacy-expert-1")
    with sqlite3.connect(old_homes["legacy-expert-1"] / ".octop" / "memory.sqlite") as connection:
        connection.execute("UPDATE checkpoints SET checkpoint_ns = ?", (old_namespace,))
        connection.commit()
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError, match="checkpoint_ns"):
            migrate_runtime_data(engine, data_dir)
    finally:
        engine.dispose()
    assert not (data_dir / "experts" / expert_id).exists()
    assert not (data_dir / "workspaces" / "workspace-1" / "runtime").exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)


@POSIX_ONLY
def test_bootstrap_creates_wrc_and_runtime_home_without_legacy_profile(tmp_path):
    from store import WorkbenchStore

    data_dir = tmp_path / "app-data"
    data_dir.mkdir(mode=0o700)
    database_url = f"sqlite:///{(data_dir / 'workbench.db').as_posix()}"
    run_contract_migrations(database_url)
    store = WorkbenchStore(database_url, data_dir)
    try:
        store.ensure_bootstrap("model-a", tmp_path / "fresh-workspace")
        with sqlite3.connect(data_dir / "workbench.db") as connection:
            workspace_id, runtime_home = connection.execute(
                "SELECT workspace_id, runtime_home FROM workspace_runtime_configs"
            ).fetchone()
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        target = Path(runtime_home)
        assert target == data_dir / "workspaces" / workspace_id / "runtime"
        assert target.is_dir()
        assert target.stat().st_mode & 0o777 == 0o700
        assert "agent_profiles" not in tables
        assert "legacy_profile_expert_map" not in tables
    finally:
        store.engine.dispose()


def test_memory_without_checkpoints_and_separate_checkpoint_database_restarts(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_two = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-2'").fetchone()[0]
    old_memory = data_dir / "agents" / "legacy-expert-2" / ".octop" / "memory.sqlite"
    # 显式 close()：Windows 上 with 不会及时释放句柄，后续 rmtree 会 WinError 32。
    legacy_connection = sqlite3.connect(old_memory)
    try:
        legacy_connection.execute("DROP TABLE checkpoints")
        legacy_connection.commit()
    finally:
        legacy_connection.close()

    apply_contract_upgrade_for_test(database_url, data_dir)
    settings = _settings(tmp_path, data_dir)
    with authorized_client(prepared_app(settings)):
        pass
    home = data_dir / "experts" / expert_two
    memory = home / ".octop" / "memory.sqlite"
    checkpoints = home / ".octop" / "checkpoints.sqlite"
    assert "checkpoints" not in _table_names(memory)
    assert "checkpoints" in _table_names(checkpoints)

    # 第二次启动必须只在独立 checkpoints.sqlite 上做 checkpoint 校验。
    with authorized_client(prepared_app(settings)):
        pass
    with sqlite3.connect(checkpoints) as connection:
        checkpoint_tuple = SqliteSaver(connection).get_tuple(
            {"configurable": {"thread_id": "conversation-expert-2", "checkpoint_ns": ""}}
        )
    assert checkpoint_tuple is not None
    assert memory.is_file()


def test_workspaces_parent_symlink_is_rejected(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    outside = tmp_path / "outside-workspaces"
    outside.mkdir()
    (data_dir / "workspaces").symlink_to(outside, target_is_directory=True)
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError) as symlink:
            migrate_runtime_data(engine, data_dir)
        assert symlink.value.code in {
            "runtime_data_symlink",
            "runtime_data_migration_failed",
            "runtime_home_symlink",
            "runtime_home_invalid",
        }
    finally:
        engine.dispose()
    assert not (outside / "workspace-1" / "runtime").exists()


def test_journal_parent_symlink_is_rejected(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    outside = tmp_path / "outside-journal"
    outside.mkdir()
    (data_dir / ".h2-runtime-migration").symlink_to(outside, target_is_directory=True)
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError) as symlink:
            migrate_runtime_data(engine, data_dir)
        assert symlink.value.code in {
            "runtime_data_symlink",
            "runtime_data_migration_failed",
            "runtime_home_symlink",
            "runtime_home_invalid",
        }
    finally:
        engine.dispose()
    assert not (outside / "journal.json").exists()


def test_no_journal_target_with_symlink_is_rejected(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute("SELECT id FROM experts WHERE name = '名称-legacy-expert-1'").fetchone()[0]
        wrc_home = connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone()[0]
    target = data_dir / "experts" / expert_id
    target.mkdir(mode=0o700, parents=True)
    outside = tmp_path / "outside-target"
    outside.mkdir()
    (target / "escape").symlink_to(outside, target_is_directory=True)
    engine = sa.create_engine(database_url)
    try:
        with pytest.raises(RuntimeError) as symlink:
            migrate_runtime_data(engine, data_dir)
        assert symlink.value.code in {
            "runtime_data_symlink",
            "runtime_data_migration_failed",
            "runtime_home_symlink",
            "runtime_home_invalid",
        }
    finally:
        engine.dispose()
    assert (target / "escape").is_symlink()
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
        ).fetchone() == (wrc_home,)


def test_new_workspace_journal_registration_is_concurrency_safe(tmp_path):
    data_dir = tmp_path / "journal-data"
    data_dir.mkdir(mode=0o700)
    source = tmp_path / "source-home"

    def register(index: int) -> Path:
        return register_new_runtime_home(
            data_dir,
            kind="workspace",
            owner_id=f"concurrent-{index}",
            runtime_id=f"runtime-{index}",
            source_home=source,
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        targets = list(executor.map(register, range(16)))
    _path, journal = load_journal(data_dir)
    assert len(journal["targets"]) == 16
    assert all(target.is_dir() for target in targets)


def test_workspace_registration_failure_compensates_database_and_journal(tmp_path, monkeypatch):
    data_dir = tmp_path / "app-data"
    settings = Settings(
        data_dir=data_dir,
        workspace_dir=tmp_path / "compensation-workspace",
        runtime="fake",
        secret_store="file",
        stream_delay=0.001,
    )
    app = prepared_app(settings)
    with authorized_client(app):
        with sqlite3.connect(data_dir / "workbench.db") as connection:
            before = tuple(
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("workspaces", "experts", "workspace_runtime_configs")
            )
        _journal_path, before_journal = load_journal(data_dir)
        before_targets = set((data_dir / "workspaces").iterdir())

        def fail_journal_write(*_args, **_kwargs):
            raise OSError("forced journal write failure")

        monkeypatch.setattr("runtime_homes.write_journal", fail_journal_write)
        with pytest.raises(WorkbenchError, match="运行目录初始化失败"):
            app.state.workspaces.create(str(tmp_path / "compensated-workspace"), "compensated")

        with sqlite3.connect(data_dir / "workbench.db") as connection:
            after = tuple(
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("workspaces", "experts", "workspace_runtime_configs")
            )
        _journal_path, after_journal = load_journal(data_dir)
        assert after == before
        assert set(after_journal["targets"]) == set(before_journal["targets"])
        assert set((data_dir / "workspaces").iterdir()) == before_targets


@POSIX_ONLY
def test_fresh_workspace_uses_new_runtime_home_and_keeps_runtime_files(tmp_path):
    data_dir = tmp_path / "app-data"
    settings = Settings(
        data_dir=data_dir,
        workspace_dir=tmp_path / "fresh-workspace",
        runtime="fake",
        secret_store="file",
        stream_delay=0.001,
    )
    app = prepared_app(settings)
    with authorized_client(app) as client:
        workspace = app.state.workspaces.create(str(tmp_path / "fresh-second"), "fresh-second")
        with sqlite3.connect(data_dir / "workbench.db") as connection:
            runtime_id, runtime_home = connection.execute(
                "SELECT runtime_id, runtime_home FROM workspace_runtime_configs WHERE workspace_id = ?",
                (workspace.id,),
            ).fetchone()
        target = Path(runtime_home)
        assert target == data_dir / "workspaces" / workspace.id / "runtime"
        assert target.is_dir()
        assert target.stat().st_mode & 0o777 == 0o700
        journal = json.loads((data_dir / ".h2-runtime-migration" / "journal.json").read_text(encoding="utf-8"))
        assert journal["targets"][f"workspace-{workspace.id}"]["origin"] == "created"
        conversation = client.post(
            "/api/workbench/conversations",
            json={"workspace_id": workspace.id, "title": "fresh runtime"},
        )
        assert conversation.status_code == 200, conversation.text
        conversation_id = conversation.json()["id"]
        _write_checkpoint(target / ".octop" / "memory.sqlite", conversation_id, runtime_id)

    # 重启后，fresh Workspace 的真实 runtime 文件仍可解析，journal 不会误判为未知目标。
    with authorized_client(prepared_app(settings)):
        pass
    checkpoint_database = target / ".octop" / "memory.sqlite"
    assert checkpoint_database.is_file()
    with sqlite3.connect(checkpoint_database) as connection:
        checkpoint_tuple = SqliteSaver(connection).get_tuple(
            {"configurable": {"thread_id": conversation_id, "checkpoint_ns": ""}}
        )
    assert checkpoint_tuple is not None
    with sqlite3.connect(data_dir / "workbench.db") as connection:
        assert connection.execute(
            "SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = ?",
            (workspace.id,),
        ).fetchone() == (str(target),)


def test_runtime_home_error_exposes_stable_code(tmp_path):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeHomeError) as blocked:
        ensure_private_dir_within(root / "linked" / "home", root, create=True)
    assert blocked.value.code == "runtime_home_invalid"
