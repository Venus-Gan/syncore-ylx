from __future__ import annotations

from pathlib import Path
from typing import get_args

import pytest


def test_domain_run_status_contract_partitions_active_and_terminal_states():
    from domain.execution import ACTIVE_STATUSES, DEFAULT_RUN_STATUS, RUN_STATUSES, TERMINAL_STATUSES, RunStatus

    assert DEFAULT_RUN_STATUS == "pending"
    assert set(get_args(RunStatus)) == set(RUN_STATUSES)
    assert set(ACTIVE_STATUSES).isdisjoint(TERMINAL_STATUSES)
    assert set(ACTIVE_STATUSES) | set(TERMINAL_STATUSES) == set(RUN_STATUSES)
    assert ACTIVE_STATUSES == ("pending", "running", "waiting_for_approval", "cancelling")
    assert TERMINAL_STATUSES == ("succeeded", "failed", "cancelled", "interrupted")


def test_domain_run_transition_contract_is_explicit_and_terminal_states_are_closed():
    from domain.execution import RUN_STATUSES, RUN_TRANSITIONS, run_transition_allowed, run_transition_sources

    assert run_transition_sources("running") == frozenset({"pending", "waiting_for_approval"})
    assert run_transition_allowed("pending", "running") is True
    assert run_transition_allowed("running", "waiting_for_approval") is True
    assert run_transition_allowed("waiting_for_approval", "running") is True
    assert run_transition_allowed("cancelling", "cancelled") is True
    for terminal in ("succeeded", "failed", "cancelled", "interrupted"):
        assert RUN_TRANSITIONS[terminal] == frozenset()
        assert all(not run_transition_allowed(terminal, target) for target in RUN_STATUSES)


def test_domain_run_transition_rejects_unknown_states():
    from domain.execution import run_transition_allowed, run_transition_sources

    with pytest.raises(ValueError, match="未知 Run 状态"):
        run_transition_allowed("unknown", "running")
    with pytest.raises(ValueError, match="未知 Run 状态"):
        run_transition_allowed("pending", "unknown")
    with pytest.raises(ValueError, match="未知 Run 状态"):
        run_transition_sources("unknown")


def test_legacy_store_and_schema_status_imports_alias_the_domain_contract():
    import schemas
    import store
    from domain.execution import ACTIVE_STATUSES, DEFAULT_RUN_STATUS, RUN_STATUSES, TERMINAL_STATUSES, RunStatus

    assert store.ACTIVE_STATUSES is ACTIVE_STATUSES
    assert store.TERMINAL_STATUSES is TERMINAL_STATUSES
    assert store.RUN_STATUSES is RUN_STATUSES
    assert store.DEFAULT_RUN_STATUS == DEFAULT_RUN_STATUS
    assert schemas.RunStatus is RunStatus


def _limits(**overrides):
    from domain.policy import ExecutionLimits

    values = {
        "wall_seconds": 60.0,
        "cpu_seconds": 30.0,
        "memory_bytes": 512 * 1024 * 1024,
        "process_count": 16,
        "output_bytes": 8 * 1024 * 1024,
    }
    values.update(overrides)
    return ExecutionLimits(**values)


def _abs(*parts: str) -> Path:
    """构造当前平台可识别的绝对路径，供 SandboxPolicy 测试使用。"""
    return Path(Path.cwd().anchor).joinpath(*parts)


def _parent_policy():
    from domain.policy import SandboxPolicy

    return SandboxPolicy(
        mode="workspace_write",
        readable_roots=(_abs("workspace"), _abs("cache")),
        writable_roots=(_abs("workspace"),),
        network="enabled",
        env_allowlist=frozenset({"HOME", "PATH"}),
        additional_toolchain_roots=(_abs("opt/toolchain"),),
        limits=_limits(),
    )


def test_sandbox_policy_narrows_roots_network_env_mode_and_limits():
    from domain.policy import SandboxPolicy

    parent = _parent_policy()
    child = SandboxPolicy(
        mode="read_only",
        readable_roots=(_abs("workspace/docs"),),
        writable_roots=(),
        network="disabled",
        env_allowlist=frozenset({"PATH"}),
        additional_toolchain_roots=(),
        limits=_limits(wall_seconds=5.0, memory_bytes=64 * 1024 * 1024),
    )

    assert parent.narrow(child) == child
    assert child.mode == "read_only"
    assert child.readable_roots == (_abs("workspace/docs"),)
    assert child.network == "disabled"
    assert child.env_allowlist == frozenset({"PATH"})
    assert child.limits.wall_seconds == 5.0


def test_sandbox_policy_rejects_root_outside_parent():
    from domain.policy import PolicyNarrowingError, SandboxPolicy

    child = SandboxPolicy(
        mode="read_only",
        readable_roots=(_abs("etc"),),
        writable_roots=(),
        network="disabled",
        env_allowlist=frozenset(),
        additional_toolchain_roots=(),
        limits=_limits(),
    )

    with pytest.raises(PolicyNarrowingError, match="readable_roots"):
        _parent_policy().narrow(child)


def test_sandbox_policy_rejects_relative_and_traversal_roots():
    from pathlib import Path

    from domain.policy import SandboxPolicy

    for bad in (Path("relative"), _abs("workspace/../etc")):
        with pytest.raises(ValueError, match="root"):
            SandboxPolicy(
                mode="read_only",
                readable_roots=(bad,),
                writable_roots=(),
                network="disabled",
                env_allowlist=frozenset(),
                additional_toolchain_roots=(),
                limits=_limits(),
            )


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ({"mode": "workspace_write"}, "mode"),
        ({"network": "enabled"}, "network"),
        ({"env_allowlist": frozenset({"HOME", "PATH", "TOKEN"})}, "env_allowlist"),
        ({"additional_toolchain_roots": (_abs("opt/other"),)}, "additional_toolchain_roots"),
        ({"limits": _limits(wall_seconds=120.0)}, "limits"),
    ],
)
def test_sandbox_policy_rejects_permission_expansion(mutation, message):
    from dataclasses import replace

    from domain.policy import PolicyNarrowingError

    parent = _parent_policy()
    if mutation.get("mode") == "workspace_write":
        parent = replace(parent, mode="read_only", writable_roots=())
    if mutation.get("network") == "enabled":
        parent = replace(parent, network="disabled")
    child = replace(
        parent,
        mode="read_only",
        readable_roots=parent.readable_roots[:1],
        writable_roots=(),
        network="disabled",
        env_allowlist=frozenset({"PATH"}),
        additional_toolchain_roots=(),
        limits=_limits(wall_seconds=5.0),
    )
    child = replace(child, **mutation)

    with pytest.raises(PolicyNarrowingError, match=message):
        parent.narrow(child)


def test_policy_hash_is_stable_and_changes_with_policy_content():
    from dataclasses import replace

    from domain.policy import policy_hash

    parent = _parent_policy()
    reordered = replace(
        parent,
        readable_roots=tuple(reversed(parent.readable_roots)),
        env_allowlist=frozenset(reversed(sorted(parent.env_allowlist))),
    )
    digest = policy_hash(parent)

    assert len(digest) == 64
    assert digest == policy_hash(reordered)
    assert digest != policy_hash(replace(parent, readable_roots=(_abs("workspace"),)))


def test_host_security_snapshot_only_adds_grant_gated_shell_to_h1_policy():
    import hashlib
    import json

    import approval_actions
    from domain.policy import host_security_policy

    snapshot = approval_actions.security_snapshot()
    assert snapshot == host_security_policy().snapshot()
    # 保留 H1 的基线摘要，精确验证唯一新增的工具名。
    assert snapshot["allowed_tools"].pop() == "shell"
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(canonical.encode("utf-8")).hexdigest() == (
        "8e36bc4f923176977524ac9322950a38a6654418b8c9f3778ed60b17c5456a47"
    )


def test_approval_actions_reexports_domain_security_contract_and_octop_adapter():
    import approval_actions
    from domain.policy import ALLOWED_TOOL_NAMES, DISABLED_TOOL_NAMES
    from security_policy import security_policy as adapter_security_policy

    assert approval_actions.ALLOWED_TOOL_NAMES is ALLOWED_TOOL_NAMES
    assert approval_actions.DISABLED_TOOL_NAMES is DISABLED_TOOL_NAMES
    assert approval_actions.security_policy is adapter_security_policy


def test_action_hash_preimage_does_not_contain_raw_sensitive_values(monkeypatch):
    import approval_actions
    from approval_actions import hash_action, normalize_hitl_event

    event = {
        "type": "hitl_required",
        "internal": {
            "type": "hitl_required",
            "request": {
                "id": "secret-hash-hitl",
                "action_requests": [
                    {
                        "name": "write_file",
                        "args": {
                            "file_path": "/notes.txt",
                            "content": "TOP-SECRET-CONTENT" * 20,
                            "api_key": "sk-live-secret",
                        },
                    }
                ],
            },
        },
    }
    normalized = normalize_hitl_event(event)
    captured: list[bytes] = []
    real_sha256 = approval_actions.hashlib.sha256

    def capture(data: bytes = b""):
        captured.append(data)
        return real_sha256(data)

    monkeypatch.setattr(approval_actions.hashlib, "sha256", capture)
    hash_action(
        "run-1",
        normalized["approval_id"],
        normalized["action_payload"],
        "config-hash",
        1,
    )

    preimage = captured[0].decode("utf-8")
    assert "sk-live-secret" not in preimage
    assert "TOP-SECRET-CONTENT" not in preimage
