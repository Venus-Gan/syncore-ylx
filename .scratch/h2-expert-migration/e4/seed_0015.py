#!/usr/bin/env python3
"""创建 H2 真实 E4 的 0015 隔离数据集；绝不触碰生产数据根。"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "app" / "backend" / "src"))

from langgraph.checkpoint.base import empty_checkpoint  # noqa: E402
from octop_memory import Memory  # noqa: E402

from migrations_runner import run_migrations  # noqa: E402
from reasoning import REASONING_LEVELS  # noqa: E402
from runtime_request import runtime_memory_namespace  # noqa: E402

NOW = "2026-12-10T09:00:00+00:00"
PROD_ROOT = (Path.home() / ".syncore-ylx").resolve()


def _write_home(home: Path, runtime_id: str, conversation_id: str, artifact_text: str) -> None:
    home.mkdir(mode=0o700, parents=True)
    (home / "MEMORY.md").write_text(f"memory-{runtime_id}", encoding="utf-8")
    artifact = home / "artifacts" / "history.txt"
    artifact.parent.mkdir(mode=0o700)
    artifact.write_text(artifact_text, encoding="utf-8")
    namespace = runtime_memory_namespace(runtime_id)
    database = home / ".octop" / "memory.sqlite"
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 用真实 Octop memory 构造完整 schema，并写入一条可被 recall 的长期记忆；
    # 同一数据库同时是 LangGraph checkpointer，确保真实 Host 能直接打开。
    memory = Memory(
        namespace=namespace,
        backend="sqlite",
        backend_config={"db_path": str(database)},
    )
    memory.create_atom(
        f"长期记忆-{runtime_id}",
        entity_name=f"e4-{runtime_id}",
        entity_type="Project",
    )
    memory.put(
        {"configurable": {"thread_id": conversation_id, "checkpoint_ns": ""}},
        empty_checkpoint(),
        {"source": "loop", "step": 0, "agent_id": runtime_id, "lc_agent_name": runtime_id},
        {},
    )
    memory.backend.close()


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: seed_0015.py <data-dir> <workspace-root>")
    data_dir = Path(sys.argv[1]).resolve()
    workspace_root = Path(sys.argv[2]).resolve()
    if data_dir == PROD_ROOT or PROD_ROOT in data_dir.parents or PROD_ROOT in workspace_root.parents:
        raise SystemExit("refusing to seed production data root")
    if data_dir.exists() or workspace_root.exists():
        raise SystemExit("seed targets must not exist")
    data_dir.mkdir(mode=0o700, parents=True)
    workspace_root.mkdir(mode=0o700, parents=True)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0015_reasoning_level")

    profiles = {
        "legacy-default": ("default", "Default Workspace"),
        "legacy-expert": ("expert", "隔离验收 Expert"),
    }
    conversations = {
        "legacy-default": "conversation-default",
        "legacy-expert": "conversation-expert",
    }
    homes = {profile_id: data_dir / "agents" / profile_id for profile_id in profiles}
    for profile_id, conversation_id in conversations.items():
        _write_home(
            homes[profile_id],
            profile_id,
            conversation_id,
            f"artifact-{profile_id}",
        )

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-e4', 'E4 隔离历史项目', ?, 'user', ?, ?, ?)",
            (str(workspace_root), NOW, NOW, NOW),
        )
        for profile_id, (kind, name) in profiles.items():
            connection.execute(
                "INSERT INTO agent_profiles "
                "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
                "provider_id, thinking, runtime_revision, reasoning_level) "
                "VALUES (?, 'workspace-e4', ?, ?, 'deepseek-chat', ?, ?, ?, ?, NULL, NULL, 1, NULL)",
                (profile_id, kind, name, f"提示词-{profile_id}", str(homes[profile_id]), NOW, NOW),
            )
        for profile_id, conversation_id in conversations.items():
            connection.execute(
                "INSERT INTO conversations (id, profile_id, title, created_at, updated_at, title_source) "
                "VALUES (?, ?, ?, ?, ?, 'auto')",
                (conversation_id, profile_id, f"历史会话-{profile_id}", NOW, NOW),
            )
            connection.execute(
                "INSERT INTO runs "
                "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
                "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
                "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, NULL, ?, NULL, NULL, NULL, 1, '', NULL)",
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
                "VALUES (?, ?, ?, ?, 'artifacts/history.txt', 'text/plain', 1, ?, 'agent_home', NULL)",
                (f"artifact-{profile_id}", profile_id, f"run-{profile_id}", "历史产物", NOW),
            )
        connection.execute(
            "INSERT INTO provider_accounts "
            "(id, name, protocol, base_url, models_path, default_headers, enabled, secret_ref, created_at, updated_at) "
            "VALUES ('test', 'test', 'openai-responses', 'https://api.codesonline.dev/v1', NULL, '{}', 1, "
            "'provider/test/api_key', ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO provider_models "
            "(provider_id, id, position, display_name, context_window, max_output_tokens, "
            "application_context_window, application_max_output_tokens, input_modalities, thinking, "
            "reasoning_levels, default_reasoning_level, metadata_source, metadata_sources, fetched_at) "
            "VALUES ('test', 'deepseek-v4.1-flash', 0, 'DeepSeek V4.1 Flash', 512000, 128000, "
            "0, 0, '[\"text\"]', 1, ?, 'medium', 'manual', '{}', NULL)",
            (json.dumps(list(REASONING_LEVELS)),),
        )
        connection.commit()

    payload = {
        "data_dir": str(data_dir),
        "workspace_root": str(workspace_root),
        "database": str(database),
        "revision": "0015_reasoning_level",
        "profiles": {key: str(value) for key, value in homes.items()},
        "conversations": conversations,
        "provider": {"id": "test", "model": "deepseek-v4.1-flash", "secret_ref": "provider/test/api_key"},
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
