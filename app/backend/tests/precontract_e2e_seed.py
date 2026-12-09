"""Playwright pre-contract 夹具：从 pre-contract 快照恢复独立验收副本。

生产侧只创建一个临时 0017 数据根并生成备份；随后用 restore_backup 恢复到独立目录，
复制 Agent Home/Workspace 文件并把副本 DB 的 Home 路径重写到副本内。验收服务只指向
恢复副本，生产侧 DB/Home 不应发生任何内容变化。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "app" / "backend" / "src"))

from langgraph.checkpoint.base import empty_checkpoint  # noqa: E402
from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: E402

from backup import create_migration_baseline, remove_restore, restore_backup  # noqa: E402
from contract_gate import prepare_runtime_migration  # noqa: E402
from migrations_runner import run_migrations  # noqa: E402

NOW = "2026-12-09T00:00:00+00:00"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            digest.update(f"L:{relative}:{os.readlink(path)}\n".encode())
        elif path.is_dir():
            digest.update(f"D:{relative}\n".encode())
        elif path.is_file():
            digest.update(f"F:{relative}:{_sha256(path)}\n".encode())
    return digest.hexdigest()


def _write_checkpoint(home: Path, thread_id: str, runtime_id: str) -> None:
    database = home / ".octop" / "memory.sqlite"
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


def _seed_production(data_dir: Path) -> tuple[Path, list[tuple[str, Path]]]:
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    workspace_root = data_dir.parent / "workspace"
    workspace_root.mkdir(parents=True, exist_ok=True)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0015_reasoning_level")

    profiles = [
        ("legacy-default", "default", "Default"),
        ("legacy-expert", "expert", "Precontract Expert"),
    ]
    homes: list[tuple[str, Path]] = []
    for profile_id, _kind, _name in profiles:
        home = data_dir / "agents" / profile_id
        home.mkdir(mode=0o700, parents=True)
        (home / "MEMORY.md").write_text(f"memory-{profile_id}", encoding="utf-8")
        (home / "artifacts").mkdir()
        (home / "artifacts" / "history.txt").write_text(f"artifact-{profile_id}", encoding="utf-8")
        _write_checkpoint(home, f"conversation-precontract-{profile_id.removeprefix('legacy-')}", profile_id)
        homes.append((profile_id, home))

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-precontract', 'Precontract', ?, 'user', ?, ?, ?)",
            (str(workspace_root.resolve()), NOW, NOW, NOW),
        )
        for profile_id, kind, name in profiles:
            home = dict(homes)[profile_id]
            connection.execute(
                "INSERT INTO agent_profiles "
                "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
                "provider_id, thinking, runtime_revision, reasoning_level) "
                "VALUES (?, 'workspace-precontract', ?, ?, 'deepseek-chat', '历史提示词', "
                "?, ?, ?, NULL, NULL, 1, NULL)",
                (profile_id, kind, name, str(home), NOW, NOW),
            )
        for conversation_id, profile_id, title in (
            ("conversation-precontract-default", "legacy-default", "Precontract Workspace 会话"),
            ("conversation-precontract-expert", "legacy-expert", "Precontract Expert 会话"),
        ):
            connection.execute(
                "INSERT INTO conversations (id, profile_id, title, created_at, updated_at, title_source) "
                "VALUES (?, ?, ?, ?, ?, 'auto')",
                (conversation_id, profile_id, title, NOW, NOW),
            )
            connection.execute(
                "INSERT INTO messages (id, conversation_id, run_id, role, content, status, created_at) "
                "VALUES (?, ?, NULL, 'user', ?, 'completed', ?)",
                (f"message-{profile_id}", conversation_id, f"历史消息-{profile_id}", NOW),
            )
            connection.execute(
                "INSERT INTO runs "
                "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
                "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
                "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, NULL, ?, NULL, NULL, NULL, 1, '', NULL)",
                (f"run-{profile_id}", conversation_id, f"operation-{profile_id}", NOW, NOW, profile_id),
            )
        connection.commit()

    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    prepare_runtime_migration(database_url, data_dir)
    return workspace_root, homes


def _restore_copy(source_data: Path, restore_data: Path, workspace_root: Path) -> dict:
    backup_root = source_data.parent / "backups"
    baseline = create_migration_baseline(
        source_data / "workbench.db",
        backup_root,
        temp_parent=source_data.parent / "baseline-restores",
    )
    remove_restore(baseline.restore)
    restored = restore_backup(baseline.backup.backup_dir, target_dir=restore_data)
    restored_db = restore_data / "workbench.db"
    os.replace(restored.database_path, restored_db)
    os.chmod(restored_db, 0o600)

    restore_workspace = restore_data / "workspace"
    shutil.copytree(workspace_root, restore_workspace)
    os.chmod(restore_workspace, 0o700)

    with sqlite3.connect(source_data / "workbench.db") as source:
        runtime_configs = source.execute(
            "SELECT id, runtime_home, legacy_agent_home FROM workspace_runtime_configs"
        ).fetchall()
        experts = source.execute("SELECT id, agent_home FROM experts").fetchall()
        mappings = source.execute(
            "SELECT legacy_profile_id, legacy_agent_home FROM legacy_profile_expert_map"
        ).fetchall()
        expert_id = source.execute(
            "SELECT expert_id FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert'"
        ).fetchone()[0]

    source_root = source_data.resolve()
    path_map: dict[str, str] = {}
    for raw_path in (
        [row[1] for row in runtime_configs]
        + [row[2] for row in runtime_configs]
        + [row[1] for row in experts]
        + [row[1] for row in mappings]
    ):
        source_home = Path(str(raw_path)).expanduser().resolve()
        try:
            relative = source_home.relative_to(source_root)
        except ValueError as exc:
            raise RuntimeError(f"运行 Home 超出生产数据根，不能隔离恢复: {source_home}") from exc
        target_home = restore_data / relative
        if not target_home.exists():
            shutil.copytree(source_home, target_home)
            os.chmod(target_home, 0o700)
        path_map[str(raw_path)] = str(target_home)

    with sqlite3.connect(restored_db) as connection:
        connection.execute("UPDATE workspaces SET root_path = ?", (str(restore_workspace.resolve()),))
        for config_id, runtime_home, legacy_home in runtime_configs:
            connection.execute(
                "UPDATE workspace_runtime_configs SET runtime_home = ?, legacy_agent_home = ? WHERE id = ?",
                (path_map[runtime_home], path_map[legacy_home], config_id),
            )
        for expert_row_id, agent_home in experts:
            connection.execute(
                "UPDATE experts SET agent_home = ?, working_root = ? WHERE id = ?",
                (path_map[agent_home], str(restore_workspace.resolve()), expert_row_id),
            )
        for legacy_profile_id, legacy_home in mappings:
            connection.execute(
                "UPDATE legacy_profile_expert_map SET legacy_agent_home = ? WHERE legacy_profile_id = ?",
                (path_map[legacy_home], legacy_profile_id),
            )
        connection.commit()
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    return {
        "restore_data": str(restore_data),
        "restore_db": str(restored_db),
        "restore_workspace": str(restore_workspace),
        "expert_id": expert_id,
        "revision": revision,
    }


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: precontract_e2e_seed.py <source-data-dir> <restore-data-dir>")
    source_data = Path(sys.argv[1]).resolve()
    restore_data = Path(sys.argv[2]).resolve()
    workspace_root, source_homes = _seed_production(source_data)
    restored = _restore_copy(source_data, restore_data, workspace_root)
    print(
        json.dumps(
            {
                "source_data": str(source_data),
                "source_database": str(source_data / "workbench.db"),
                "source_workspace": str(workspace_root.resolve()),
                "source_homes": {profile_id: str(home) for profile_id, home in source_homes},
                **restored,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
