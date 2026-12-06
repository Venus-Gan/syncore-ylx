from __future__ import annotations

import pytest

from runtime_backend import RuntimeWorkspaceBackend


def test_private_runtime_scan_is_empty_without_weakening_workspace_root(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "visible.txt").write_text("visible", encoding="utf-8")
    (workspace / ".octop" / "_builtin_skills").mkdir(parents=True)
    (workspace / ".octop" / "_builtin_skills" / "SKILL.md").write_text("private", encoding="utf-8")
    agent_home = tmp_path / "agent-home"
    backend = RuntimeWorkspaceBackend(root_dir=workspace, virtual_mode=True, agent_home=agent_home)

    private = backend.ls("/.octop/_builtin_skills")
    assert private.error is None
    assert private.entries == []
    host_private = tmp_path / "agent-home" / ".octop" / "_builtin_skills"
    host_private.mkdir(parents=True)
    assert backend.ls(str(host_private)).entries == []
    context = agent_home / "AGENTS.md"
    context.write_text("host context", encoding="utf-8")
    downloaded = backend.download_files([str(context), str(agent_home / "MEMORY.md")])
    assert downloaded[0].content == b"host context"
    assert downloaded[1].content == b""
    assert downloaded[0].error is None and downloaded[1].error is None
    assert any(item["path"].endswith("visible.txt") for item in backend.ls("/").entries or [])
    with pytest.raises(ValueError):
        backend.ls("/../outside")
    with pytest.raises(ValueError):
        backend.write("/../outside.txt", "escape")
    assert not (tmp_path / "outside.txt").exists()
