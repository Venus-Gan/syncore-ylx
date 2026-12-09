"""Playwright pre-contract 夹具：在临时数据根建立 0017 E0 副本。

这不是生产入口，不复制运行数据，也不应用 0018；仅用于浏览器验证 pre-contract
模式能在 0017 读取历史 Conversation 与 Expert 列表。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "app" / "backend" / "src"))

from migrations_runner import run_migrations  # noqa: E402

NOW = "2026-12-09T00:00:00+00:00"


def main() -> int:
    data_dir = Path(sys.argv[1]).resolve()
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    workspace_root = data_dir.parent / "precontract-workspace"
    workspace_root.mkdir(parents=True, exist_ok=True)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0015_reasoning_level")

    default_home = data_dir / "agents" / "legacy-default"
    expert_home = data_dir / "agents" / "legacy-expert"
    default_home.mkdir(parents=True)
    expert_home.mkdir(parents=True)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-precontract', 'Precontract', ?, 'user', ?, ?, ?)",
            (str(workspace_root.resolve()), NOW, NOW, NOW),
        )
        for profile_id, kind, home, name in (
            ("legacy-default", "default", default_home, "Default"),
            ("legacy-expert", "expert", expert_home, "Precontract Expert"),
        ):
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
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute(
            "SELECT expert_id FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert'"
        ).fetchone()[0]
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    print(
        json.dumps(
            {
                "data_dir": str(data_dir),
                "workspace_dir": str(workspace_root.resolve()),
                "expert_id": expert_id,
                "revision": revision,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
