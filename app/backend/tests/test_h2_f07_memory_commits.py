from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from conftest import operation_id
from sqlalchemy import select

from application.memory_commits.use_cases import MemoryCommitCommands
from backup import backup_host_database, remove_restore, restore_backup
from db_models import RunAttemptRecord
from errors import ConflictError
from persistence.memory_commit_service import MemoryCommitService


def _bootstrap(client) -> dict:
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def _create_expert(client, name: str = "记忆专家") -> dict:
    response = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": "你负责记录长期记忆。"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_expert_conversation(client, expert_id: str) -> dict:
    response = client.post(
        f"/api/workbench/experts/{expert_id}/conversations",
        json={"title": "专家直属会话"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_workspace_conversation(client, workspace_id: str) -> dict:
    response = client.post(
        "/api/workbench/conversations",
        json={"title": "工作区会话", "workspace_id": workspace_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_memory_commit_records_source_hash_and_revision_with_idempotency(client):
    data = _bootstrap(client)
    expert = _create_expert(client)
    conversation = _create_expert_conversation(client, expert["id"])
    content = "用户偏好：长期记忆必须显式提交。"

    created = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": content,
            "idempotency_key": "f07-create-1",
        },
    )
    assert created.status_code == 201, created.text
    commit = created.json()
    assert commit["owner_kind"] == "expert"
    assert commit["owner_id"] == expert["id"]
    assert commit["source_conversation_id"] == conversation["id"]
    assert commit["content"] == content
    assert commit["content_hash"] == hashlib.sha256(content.encode("utf-8")).hexdigest()
    assert commit["revision"] == 1
    assert commit["review_status"] == "pending"
    assert commit["revoked"] is False
    assert commit["deleted"] is False
    assert commit["supersedes_id"] is None

    replay = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": content,
            "idempotency_key": "f07-create-1",
        },
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == commit["id"]

    second = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "用户偏好：跨作用域复制需要显式审查。",
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["revision"] == 2
    assert second.json()["id"] != commit["id"]

    listed = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [second.json()["id"], commit["id"]]

    # 另一个 Workspace 同 ID 不存在；这里用真实 Workspace owner 验证列表不串作用域。
    workspace_id = data["current_workspace_id"]
    workspace_list = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "workspace", "owner_id": workspace_id},
    )
    assert workspace_list.status_code == 200, workspace_list.text
    assert workspace_list.json() == []


def test_memory_owner_scope_isolation_and_invalid_owners_are_rejected(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client, "隔离专家")
    other_expert = _create_expert(client, "另一个专家")
    expert_conversation = _create_expert_conversation(client, expert["id"])
    workspace_conversation = _create_workspace_conversation(client, workspace_id)

    mismatch = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "workspace",
            "owner_id": workspace_id,
            "source_conversation_id": expert_conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "不应写入错误作用域",
        },
    )
    assert mismatch.status_code == 422, mismatch.text
    assert mismatch.json()["error"]["code"] == "memory_commit_owner_mismatch"

    workspace_expert_owner = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "workspace_expert",
            "owner_id": "instance-1",
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "WorkspaceExpert 不能拥有长期记忆",
        },
    )
    assert workspace_expert_owner.status_code == 422

    runtime_without_source = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "actor_kind": "runtime",
            "actor_id": "run-1",
            "content": "runtime 候选事实必须可追踪",
        },
    )
    assert runtime_without_source.status_code == 422
    assert runtime_without_source.json()["error"]["code"] == "memory_commit_source_required"

    workspace_commit = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "workspace",
            "owner_id": workspace_id,
            "source_conversation_id": workspace_conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "Workspace 共享记忆",
        },
    )
    assert workspace_commit.status_code == 201, workspace_commit.text

    expert_list = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
    )
    workspace_list = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "workspace", "owner_id": workspace_id},
    )
    other_list = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "expert", "owner_id": other_expert["id"]},
    )
    assert expert_list.json() == []
    assert [item["id"] for item in workspace_list.json()] == [workspace_commit.json()["id"]]
    assert other_list.json() == []

    # 作用域外读取/撤销/删除统一返回 404，不泄露目标是否存在。
    cross_read = client.get(
        f"/api/workbench/memory-commits/{workspace_commit.json()['id']}",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
    )
    assert cross_read.status_code == 404
    assert cross_read.json()["error"]["code"] == "memory_commit_not_found"

    idempotency_conflict = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "workspace",
            "owner_id": workspace_id,
            "source_conversation_id": workspace_conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "不同内容",
            "idempotency_key": "f07-isolation-key",
        },
    )
    assert idempotency_conflict.status_code == 201
    conflict = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "workspace",
            "owner_id": workspace_id,
            "source_conversation_id": workspace_conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "复用同一幂等键",
            "idempotency_key": "f07-isolation-key",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "memory_commit_idempotency_conflict"

    cross_supersedes = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": expert_conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "不能替代 Workspace 记忆",
            "supersedes_id": workspace_commit.json()["id"],
        },
    )
    assert cross_supersedes.status_code == 422
    assert cross_supersedes.json()["error"]["code"] == "memory_commit_supersedes_invalid"


def test_review_copy_supersede_revoke_and_soft_delete_keep_source_chain(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client, "审查专家")
    expert_conversation = _create_expert_conversation(client, expert["id"])

    created = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": expert_conversation["id"],
            "actor_kind": "runtime",
            "actor_id": "run-runtime",
            "content": "候选事实：需要用户审查后才能复用。",
        },
    )
    assert created.status_code == 201, created.text
    commit = created.json()
    assert commit["actor_kind"] == "runtime"

    runtime_review = client.post(
        f"/api/workbench/memory-commits/{commit['id']}/review",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
        json={"decision": "approved", "actor_kind": "runtime", "actor_id": "run-runtime"},
    )
    assert runtime_review.status_code == 422
    assert runtime_review.json()["error"]["code"] == "memory_commit_review_forbidden"

    approved = client.post(
        f"/api/workbench/memory-commits/{commit['id']}/review",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
        json={"decision": "approved", "actor_kind": "user", "actor_id": "reviewer"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["review_status"] == "approved"
    assert approved.json()["reviewed_at"]
    assert approved.json()["reviewed_by_id"] == "reviewer"

    final_conflict = client.post(
        f"/api/workbench/memory-commits/{commit['id']}/review",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
        json={"decision": "rejected", "actor_kind": "user", "actor_id": "reviewer"},
    )
    assert final_conflict.status_code == 409
    assert final_conflict.json()["error"]["code"] == "memory_commit_review_final"

    copied = client.post(
        f"/api/workbench/memory-commits/{commit['id']}/copy",
        json={
            "source_owner_kind": "expert",
            "source_owner_id": expert["id"],
            "target_owner_kind": "workspace",
            "target_owner_id": workspace_id,
            "actor_kind": "user",
            "actor_id": "reviewer",
        },
    )
    assert copied.status_code == 201, copied.text
    copy = copied.json()
    assert copy["owner_kind"] == "workspace"
    assert copy["owner_id"] == workspace_id
    assert copy["copied_from_id"] == commit["id"]
    assert copy["source_conversation_id"] == expert_conversation["id"]
    assert copy["content_hash"] == commit["content_hash"]
    assert copy["revision"] == 1
    assert copy["review_status"] == "pending"

    copied_again = client.post(
        f"/api/workbench/memory-commits/{commit['id']}/copy",
        json={
            "source_owner_kind": "expert",
            "source_owner_id": expert["id"],
            "target_owner_kind": "workspace",
            "target_owner_id": workspace_id,
            "actor_kind": "user",
            "actor_id": "reviewer",
        },
    )
    assert copied_again.status_code == 201, copied_again.text
    assert copied_again.json()["id"] == copy["id"]

    reviewed_copy = client.post(
        f"/api/workbench/memory-commits/{copy['id']}/review",
        params={"owner_kind": "workspace", "owner_id": workspace_id},
        json={"decision": "approved", "actor_kind": "user", "actor_id": "reviewer"},
    )
    assert reviewed_copy.status_code == 200, reviewed_copy.text
    assert reviewed_copy.json()["review_status"] == "approved"

    superseding = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": expert_conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "修订事实：长期记忆必须保留来源链。",
            "supersedes_id": commit["id"],
        },
    )
    assert superseding.status_code == 201, superseding.text
    assert superseding.json()["revision"] == commit["revision"] + 1
    assert superseding.json()["supersedes_id"] == commit["id"]

    revoked = client.post(
        f"/api/workbench/memory-commits/{superseding.json()['id']}/revoke",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
        json={"actor_kind": "user", "actor_id": "reviewer"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["revoked"] is True
    assert revoked.json()["revoked_at"]
    assert revoked.json()["revoked_by_id"] == "reviewer"

    default_list = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
    )
    assert [item["id"] for item in default_list.json()] == [commit["id"]]
    revoked_list = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "expert", "owner_id": expert["id"], "include_revoked": True},
    )
    assert {item["id"] for item in revoked_list.json()} == {commit["id"], superseding.json()["id"]}

    hidden = client.get(
        f"/api/workbench/memory-commits/{superseding.json()['id']}",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
    )
    assert hidden.status_code == 404
    visible = client.get(
        f"/api/workbench/memory-commits/{superseding.json()['id']}",
        params={"owner_kind": "expert", "owner_id": expert["id"], "include_revoked": True},
    )
    assert visible.status_code == 200
    assert visible.json()["revoked"] is True

    deleted = client.delete(
        f"/api/workbench/memory-commits/{commit['id']}",
        params={"owner_kind": "expert", "owner_id": expert["id"], "actor_id": "deleter"},
    )
    assert deleted.status_code == 204, deleted.text
    repeated = client.delete(
        f"/api/workbench/memory-commits/{commit['id']}",
        params={"owner_kind": "expert", "owner_id": expert["id"], "actor_id": "deleter"},
    )
    assert repeated.status_code == 204, repeated.text
    deleted_visible = client.get(
        f"/api/workbench/memory-commits/{commit['id']}",
        params={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "include_deleted": True,
            "include_revoked": True,
        },
    )
    assert deleted_visible.status_code == 200, deleted_visible.text
    assert deleted_visible.json()["deleted"] is True
    assert deleted_visible.json()["deleted_by_id"] == "deleter"
    assert deleted_visible.json()["source_conversation_id"] == expert_conversation["id"]
    assert (
        deleted_visible.json()["content_hash"]
        == hashlib.sha256("候选事实：需要用户审查后才能复用。".encode()).hexdigest()
    )


def test_runtime_and_checkpoint_paths_never_write_host_long_term_memory(client):
    source_root = __import__("pathlib").Path(__file__).resolve().parents[1] / "src"
    guarded = [
        source_root / "runtime",
        source_root / "execution",
        source_root / "runtime_adapter.py",
        source_root / "runtime_backend.py",
        source_root / "runtime_events.py",
        source_root / "runtime_fake.py",
        source_root / "runtime_port.py",
    ]
    forbidden = ("MemoryCommitRecord", "memory_commits", "application.memory_commits")
    checked: list[str] = []
    for target in guarded:
        targets = [target] if target.is_file() else list(target.rglob("*.py"))
        for path in targets:
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                assert needle not in text, f"{path} 不应直接写入长期记忆：{needle}"
            checked.append(str(path))
    assert checked

    expert = _create_expert(client, "checkpoint 排除专家")
    conversation = _create_expert_conversation(client, expert["id"])
    created = client.post(
        f"/api/workbench/conversations/{conversation['id']}/runs",
        json={"message": "只执行一次普通回复", "operation_id": operation_id("f07-no-memory")},
    )
    assert created.status_code == 202, created.text
    run_id = created.json()["run"]["id"]
    import time

    for _ in range(100):
        status = client.get(f"/api/workbench/runs/{run_id}").json()["status"]
        if status in {"succeeded", "failed", "cancelled", "interrupted"}:
            break
        time.sleep(0.02)
    assert status in {"succeeded", "failed"}

    listed = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "expert", "owner_id": expert["id"]},
    )
    assert listed.status_code == 200, listed.text
    assert listed.json() == []


def test_source_chain_is_normalized_from_conversation_run_and_attempt(client):
    store = client.app.state.store
    expert = _create_expert(client, "来源链专家")
    conversation = _create_expert_conversation(client, expert["id"])
    run, _ = store.create_run(conversation["id"], operation_id("f07-source"), "来源链")
    with store.sessions() as session:
        attempt = session.scalar(select(RunAttemptRecord).where(RunAttemptRecord.run_id == run.id))
    assert attempt is not None

    created = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": conversation["id"],
            "source_run_id": run.id,
            "source_attempt_id": attempt.id,
            "actor_kind": "runtime",
            "actor_id": "attempt:" + attempt.id,
            "content": "带完整来源链的候选事实",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["source_conversation_id"] == conversation["id"]
    assert created.json()["source_run_id"] == run.id
    assert created.json()["source_attempt_id"] == attempt.id

    attempt_only = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_attempt_id": attempt.id,
            "actor_kind": "runtime",
            "actor_id": "attempt:" + attempt.id,
            "content": "只提供 Attempt 时由应用补齐来源链",
        },
    )
    assert attempt_only.status_code == 201, attempt_only.text
    assert attempt_only.json()["source_conversation_id"] == conversation["id"]
    assert attempt_only.json()["source_run_id"] == run.id
    assert attempt_only.json()["source_attempt_id"] == attempt.id

    workspace_conversation = _create_workspace_conversation(client, _bootstrap(client)["current_workspace_id"])
    mismatch = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": workspace_conversation["id"],
            "source_run_id": run.id,
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "来源 Run 与 Conversation 不一致",
        },
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "memory_commit_source_mismatch"


def test_superseding_an_older_revision_allocates_the_next_owner_revision(client):
    expert = _create_expert(client, "revision 专家")
    conversation = _create_expert_conversation(client, expert["id"])
    first = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "第一版事实",
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "第二版事实",
            "supersedes_id": first.json()["id"],
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["revision"] == 2

    third = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "expert",
            "owner_id": expert["id"],
            "source_conversation_id": conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "基于旧版本的另一条修订",
            "supersedes_id": first.json()["id"],
        },
    )
    assert third.status_code == 201, third.text
    assert third.json()["revision"] == 3
    assert third.json()["supersedes_id"] == first.json()["id"]


def test_permanent_workspace_delete_hard_deletes_owner_memory_and_backup_has_no_orphans(client):
    _bootstrap(client)
    root = client.app.state.settings.workspace_dir.parent / "f07-delete-memory-workspace"
    created_workspace = client.post(
        "/api/workbench/workspaces",
        json={"name": "待删除记忆工作区", "root_path": str(root)},
    )
    assert created_workspace.status_code == 201, created_workspace.text
    workspace = created_workspace.json()
    conversation = _create_workspace_conversation(client, workspace["id"])
    created = client.post(
        "/api/workbench/memory-commits",
        json={
            "owner_kind": "workspace",
            "owner_id": workspace["id"],
            "source_conversation_id": conversation["id"],
            "actor_kind": "user",
            "actor_id": "local-user",
            "content": "随 Workspace 永久删除的长期记忆",
        },
    )
    assert created.status_code == 201, created.text

    archived = client.post(f"/api/workbench/workspaces/{workspace['id']}/archive")
    assert archived.status_code == 200, archived.text
    deleted = client.delete(f"/api/workbench/workspaces/{workspace['id']}")
    assert deleted.status_code == 204, deleted.text

    missing_owner = client.get(
        "/api/workbench/memory-commits",
        params={"owner_kind": "workspace", "owner_id": workspace["id"]},
    )
    assert missing_owner.status_code == 404
    assert missing_owner.json()["error"]["code"] == "workspace_not_found"

    database_url = client.app.state.settings.resolved_database_url
    database = Path(database_url.removeprefix("sqlite:///"))
    backup_root = client.app.state.settings.data_dir.parent / "f07-backups"
    result = backup_host_database(database, backup_root)
    ownership = result.manifest["baseline"]["ownership"]
    assert ownership["memory_commits"]["total"] == 0
    assert all(value == 0 for value in ownership["orphans"].values())

    restored = restore_backup(result.backup_dir, temp_parent=backup_root / "restores")
    try:
        assert restored.history_counts["memory_commits"] == 0
        assert restored.schema_before["missing_tables"] == []
        assert restored.foreign_key_violations == 0
    finally:
        remove_restore(restored)


def test_concurrent_idempotent_create_returns_existing_and_rejects_different_payload(client):
    _bootstrap(client)
    store = client.app.state.store
    expert = _create_expert(client, "并发幂等专家")
    conversation = _create_expert_conversation(client, expert["id"])
    commands = MemoryCommitCommands(MemoryCommitService(store.sessions))

    barrier = Barrier(2)

    def create(content: str, key: str):
        barrier.wait()
        return commands.create(
            owner_kind="expert",
            owner_id=expert["id"],
            source_conversation_id=conversation["id"],
            actor_kind="user",
            actor_id="local-user",
            content=content,
            idempotency_key=key,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        same_results = list(pool.map(lambda _: create("并发同一提交", "f07-concurrent-same"), range(2)))
    assert same_results[0].id == same_results[1].id
    assert same_results[0].revision == same_results[1].revision == 1

    barrier = Barrier(2)

    def create_different(content: str):
        barrier.wait()
        return commands.create(
            owner_kind="expert",
            owner_id=expert["id"],
            source_conversation_id=conversation["id"],
            actor_kind="user",
            actor_id="local-user",
            content=content,
            idempotency_key="f07-concurrent-different",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create_different, "并发内容 A"), pool.submit(create_different, "并发内容 B")]
    outcomes = []
    for future in futures:
        try:
            outcomes.append(future.result())
        except ConflictError as exc:
            assert exc.code == "memory_commit_idempotency_conflict"
            outcomes.append(exc)
    assert sum(not isinstance(item, ConflictError) for item in outcomes) == 1
    assert sum(isinstance(item, ConflictError) for item in outcomes) == 1
