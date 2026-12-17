#!/usr/bin/env python3
"""在真实 0014 Host DB 的只读副本上建立可隔离迁移的 0015 数据集。

不读取/写入生产数据根；所有 Home/Workspace 都重定位到 .e2e-data/prod-migration-copy。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path("/home/system/DSHProjet/syncore-ylx")
BASE = ROOT / ".e2e-data/prod-migration-copy"
SOURCE = BASE / "source"
PRISTINE = BASE / "source-0014-pristine"
WORKSPACES = BASE / "workspaces"
PROD = Path.home() / ".syncore-ylx"
NOW = "2026-12-10T09:45:00+00:00"
sys.path.insert(0, str(ROOT / "app" / "backend" / "src"))

from langgraph.checkpoint.base import empty_checkpoint  # noqa: E402
from octop_memory import Memory  # noqa: E402

from migrations_runner import current_migration_revision, run_migrations  # noqa: E402
from runtime_request import runtime_memory_namespace  # noqa: E402

TEST_WORKSPACE_ID = "workspace-e4-test"
TEST_DEFAULT_ID = "legacy-default-test"
TEST_EXPERT_ID = "legacy-expert-test"
TEST_CONVERSATIONS = {
    TEST_DEFAULT_ID: "conversation-default",
    TEST_EXPERT_ID: "conversation-expert",
}


def _write_home(home: Path, runtime_id: str, conversation_id: str, artifact_text: str) -> None:
    home.mkdir(mode=0o700, parents=True)
    (home / "MEMORY.md").write_text(f"memory-{runtime_id}", encoding="utf-8")
    artifact = home / "artifacts" / "history.txt"
    artifact.parent.mkdir(mode=0o700)
    artifact.write_text(artifact_text, encoding="utf-8")
    namespace = runtime_memory_namespace(runtime_id)
    database = home / ".octop" / "memory.sqlite"
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    memory = Memory(namespace=namespace, backend="sqlite", backend_config={"db_path": str(database)})
    memory.create_atom(f"长期记忆-{runtime_id}", entity_name=f"e4-{runtime_id}", entity_type="Project")
    memory.put(
        {"configurable": {"thread_id": conversation_id, "checkpoint_ns": ""}},
        empty_checkpoint(),
        {"source": "loop", "step": 0, "agent_id": runtime_id, "lc_agent_name": runtime_id},
        {},
    )
    memory.backend.close()


def main() -> int:
    if SOURCE == PROD or PROD in SOURCE.parents or PROD in BASE.parents:
        raise SystemExit("refusing to operate on production root")
    database = SOURCE / "workbench.db"
    if current_migration_revision(f"sqlite:///{database.as_posix()}") != "0014_workspace_conversation_archive":
        raise SystemExit("source copy is not at 0014; refusing to modify")
    if not PRISTINE.exists():
        shutil.copytree(SOURCE, PRISTINE)
        print(f"pristine copy: {PRISTINE}")

    WORKSPACES.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        real_workspaces = connection.execute("SELECT id, name, root_path FROM workspaces ORDER BY created_at").fetchall()
        real_profiles = connection.execute("SELECT id, agent_home FROM agent_profiles ORDER BY created_at").fetchall()
        workspace_map = {}
        for workspace_id, name, root_path in real_workspaces:
            target = WORKSPACES / workspace_id
            target.mkdir(mode=0o700, parents=True, exist_ok=True)
            workspace_map[str(workspace_id)] = {"source_root": str(root_path), "isolated_root": str(target), "name": name}
            connection.execute("UPDATE workspaces SET root_path = ? WHERE id = ?", (str(target), workspace_id))
        profile_map = {}
        for profile_id, old_home in real_profiles:
            target = SOURCE / "agents" / profile_id
            target.mkdir(mode=0o700, parents=True, exist_ok=True)
            profile_map[str(profile_id)] = {"source_home": str(old_home), "isolated_home": str(target)}
            connection.execute("UPDATE agent_profiles SET agent_home = ? WHERE id = ?", (str(target), profile_id))
        connection.commit()

    run_migrations(f"sqlite:///{database.as_posix()}", "0015_reasoning_level")

    # 真实副本的 test 模型窗口元数据为 context_window=1/max_output=0，真实 Run 会在
    # 模型调用前因输入预算失败；仅在隔离副本内修正为实际模型能力。
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE provider_models SET context_window=512000, max_output_tokens=128000, "
            "application_context_window=0, application_max_output_tokens=0, thinking=1, "
            "metadata_source='manual' WHERE provider_id='test' AND id='deepseek-v4.1-flash'"
        )
        connection.commit()

    test_workspace_root = WORKSPACES / TEST_WORKSPACE_ID
    test_workspace_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    test_homes = {
        TEST_DEFAULT_ID: SOURCE / "agents" / TEST_DEFAULT_ID,
        TEST_EXPERT_ID: SOURCE / "agents" / TEST_EXPERT_ID,
    }
    for profile_id, conversation_id in TEST_CONVERSATIONS.items():
        _write_home(test_homes[profile_id], profile_id, conversation_id, f"artifact-{profile_id}")

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES (?, 'E4 测试工作区', ?, 'user', ?, ?, ?)",
            (TEST_WORKSPACE_ID, str(test_workspace_root), NOW, NOW, NOW),
        )
        profiles = {
            TEST_DEFAULT_ID: ("default", "E4 测试 Default"),
            TEST_EXPERT_ID: ("expert", "E4 测试 Expert"),
        }
        for profile_id, (kind, name) in profiles.items():
            connection.execute(
                "INSERT INTO agent_profiles "
                "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
                "provider_id, thinking, runtime_revision, reasoning_level) "
                "VALUES (?, ?, ?, ?, 'deepseek-v4.1-flash', ?, ?, ?, ?, 'test', 1, 1, 'medium')",
                (profile_id, TEST_WORKSPACE_ID, kind, name, f"提示词-{profile_id}", str(test_homes[profile_id]), NOW, NOW),
            )
        for profile_id, conversation_id in TEST_CONVERSATIONS.items():
            artifact_text = f"artifact-{profile_id}"
            connection.execute(
                "INSERT INTO conversations (id, profile_id, title, created_at, updated_at, title_source) "
                "VALUES (?, ?, ?, ?, ?, 'auto')",
                (conversation_id, profile_id, f"历史会话-{profile_id}", NOW, NOW),
            )
            connection.execute(
                "INSERT INTO runs "
                "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
                "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
                "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, NULL, ?, 'test', 'deepseek-v4.1-flash', 1, 1, '', 'medium')",
                (f"run-{profile_id}", conversation_id, f"operation-{profile_id}", NOW, NOW, profile_id),
            )
            connection.execute(
                "INSERT INTO messages (id, conversation_id, run_id, role, content, status, created_at) "
                "VALUES (?, ?, NULL, 'user', '历史消息', 'completed', ?)",
                (f"message-{profile_id}", conversation_id, NOW),
            )
            connection.execute(
                "INSERT INTO artifacts "
                "(id, profile_id, run_id, name, relative_path, content_type, size, created_at, "
                "root_kind, content_hash) "
                "VALUES (?, ?, ?, '历史产物', 'artifacts/history.txt', 'text/plain', ?, ?, 'agent_home', NULL)",
                (f"artifact-{profile_id}", profile_id, f"run-{profile_id}", len(artifact_text.encode()), NOW),
            )
        connection.commit()

        production_roots = [str(PROD), "/home/system/syncore-workspace", "/home/system/DSHProjet/home"]
        residuals = []
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            for row in connection.execute(f'PRAGMA table_info("{table}")'):
                column = row[1]
                if str(row[2]).upper() not in {"TEXT", "VARCHAR", "CHAR", "CLOB"}:
                    continue
                for root in production_roots:
                    count = connection.execute(
                        f'SELECT COUNT(*) FROM "{table}" WHERE instr(CAST("{column}" AS TEXT), ?) > 0', (root,)
                    ).fetchone()[0]
                    if count:
                        residuals.append({"table": table, "column": column, "root": root, "rows": count})
                exact = connection.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE CAST("{column}" AS TEXT) = ?', ("/home/system/DSHProjet",)
                ).fetchone()[0]
                if exact:
                    residuals.append({"table": table, "column": column, "root": "/home/system/DSHProjet", "rows": exact})
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        counts = {
            table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in ("workspaces", "agent_profiles", "conversations", "messages", "runs", "artifacts")
        }

    payload = {
        "source": str(SOURCE),
        "pristine": str(PRISTINE),
        "revision": revision,
        "counts": counts,
        "workspace_map": workspace_map,
        "test_workspace": {"id": TEST_WORKSPACE_ID, "root": str(test_workspace_root)},
        "real_profile_map": profile_map,
        "test_profiles": {key: str(value) for key, value in test_homes.items()},
        "production_path_residuals": residuals,
    }
    out = ROOT / ".scratch/h2-expert-migration/e4-prod"
    out.mkdir(parents=True, exist_ok=True)
    (out / "copy-0015-seed.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if residuals:
        raise SystemExit("production paths still present in copied DB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
