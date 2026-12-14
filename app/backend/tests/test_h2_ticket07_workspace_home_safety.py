from __future__ import annotations

import os

import pytest

from store import WorkbenchStore
from workspaces import WorkspaceService


def _service(tmp_path) -> tuple[WorkspaceService, object]:
    data_root = tmp_path / "data"
    data_root.mkdir()
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'home-safety.db').as_posix()}")
    store.create_all()
    return WorkspaceService(store.sessions, data_root, "deepseek-chat"), data_root


def _marker(path):
    path.mkdir(parents=True, exist_ok=True)
    marker = path / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    return marker


@pytest.mark.parametrize(
    "raw_name,create",
    [
        ("", False),
        ("agents", True),
        ("workspaces", True),
        ("experts", True),
        ("workspaces/workspace-1", True),
    ],
)
def test_runtime_home_guard_rejects_data_root_and_intermediate_directories(tmp_path, raw_name, create):
    service, data_root = _service(tmp_path)
    target = data_root / raw_name if raw_name else data_root
    if create:
        _marker(target)
    else:
        _marker(data_root)

    service.delete_agent_homes([("unsafe", str(target))])
    service.delete_agent_homes([("unsafe-trailing", str(target) + "/")])

    assert (data_root / raw_name if raw_name else data_root).is_dir()
    assert (data_root / raw_name / "keep.txt" if raw_name else data_root / "keep.txt").is_file()


def test_runtime_home_guard_rejects_trailing_separator(tmp_path):
    service, data_root = _service(tmp_path)
    home = data_root / "agents" / "agent-trailing"
    marker = _marker(home)

    service.delete_agent_homes([("trailing", str(home) + "/")])

    assert marker.is_file()
    assert home.is_dir()


def test_runtime_home_guard_rejects_symlink_home_and_ancestor(tmp_path):
    service, data_root = _service(tmp_path)
    target = data_root / "agents" / "agent-target"
    marker = _marker(target)
    link = data_root / "agents" / "agent-link"
    ancestor_link = data_root / "agents-link"
    try:
        os.symlink(target, link, target_is_directory=True)
        os.symlink(data_root / "agents", ancestor_link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"当前平台不支持目录 symlink: {exc}")

    service.delete_agent_homes([("symlink", str(link))])
    service.delete_agent_homes([("symlink-ancestor", str(ancestor_link / "agent-target"))])

    assert marker.is_file()
    assert target.is_dir()


def test_runtime_home_guard_rejects_path_escape(tmp_path):
    service, data_root = _service(tmp_path)
    outside = tmp_path / "outside"
    marker = _marker(outside)

    service.delete_agent_homes([("escape", str(data_root / "agents" / ".." / "outside"))])

    assert marker.is_file()
    assert outside.is_dir()


def test_runtime_home_guard_deletes_only_exact_canonical_homes(tmp_path):
    service, data_root = _service(tmp_path)
    agent_home = data_root / "agents" / "agent-1"
    workspace_runtime = data_root / "workspaces" / "workspace-1" / "runtime"
    expert_home = data_root / "experts" / "expert-1"
    for home in (agent_home, workspace_runtime, expert_home):
        _marker(home)

    service.delete_agent_homes(
        [
            ("agent-1", str(agent_home)),
            ("workspace-1", str(workspace_runtime)),
            ("expert-1", str(expert_home)),
        ]
    )

    assert not agent_home.exists()
    assert not workspace_runtime.exists()
    assert (data_root / "workspaces" / "workspace-1").is_dir()
    assert not expert_home.exists()
