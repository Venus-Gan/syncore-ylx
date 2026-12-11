from __future__ import annotations

import asyncio
import hashlib
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from conftest import authorized_client, create_test_app, operation_id
from sqlalchemy import select
from test_h2_f06_workspace_expert_main_switch import (
    TERMINAL_EVENTS,
    CapturingFakeRuntime,
    _events,
)

from contract_gate import initialize_empty_contract
from db_models import ExecutionSnapshotRecord, ExpertRecord, MemoryCommitRecord, RunAttemptRecord, RunRecord
from errors import WorkbenchError
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0027
from migrations_runner import current_migration_revision, run_migrations


def _create_expert(client, *, prompt="原始提示词", name="F10 专家"):
    response = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": prompt, "model": "expert-model"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_workspace_conversation(client, workspace_id):
    response = client.post(
        "/api/workbench/conversations",
        json={"title": "F10 会话", "workspace_id": workspace_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _add_instance(client, workspace_id, expert_id):
    response = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": workspace_id, "expert_id": expert_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _attach(client, conversation_id, workspace_expert_id):
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/participants",
        json={"workspace_expert_id": workspace_expert_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _set_composition(client, conversation_id, workspace_expert_id):
    response = client.patch(
        f"/api/workbench/conversations/{conversation_id}/next-composition",
        json={
            "primary_workspace_expert_id": workspace_expert_id,
            "participant_workspace_expert_ids": [workspace_expert_id],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _start_hitl_run(client, conversation_id):
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={
            "message": "请审批并写入报告",
            "operation_id": operation_id(f"f10-{uuid.uuid4().hex[:8]}"),
        },
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["run"]["id"]
    _events(client, run_id, {"approval.required", *TERMINAL_EVENTS})
    return run_id


def _attempt_rows(store, run_id):
    with store.sessions() as session:
        return list(
            session.scalars(
                select(RunAttemptRecord).where(RunAttemptRecord.run_id == run_id).order_by(RunAttemptRecord.attempt_no)
            )
        )


def _snapshot(store, snapshot_id):
    with store.sessions() as session:
        return session.get(ExecutionSnapshotRecord, snapshot_id)


def test_snapshot_freezes_full_prompt_and_hitl_resume_ignores_live_expert(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        expert = _create_expert(client, prompt="PROMPT-A")
        conversation = client.post(
            f"/api/workbench/experts/{expert['id']}/conversations",
            json={"title": "提示词冻结"},
        )
        assert conversation.status_code == 200, conversation.text
        conversation = conversation.json()

        run_id = _start_hitl_run(client, conversation["id"])
        store = app.state.store
        attempt = _attempt_rows(store, run_id)[0]
        assert attempt.status == "waiting_for_approval"
        snapshot = _snapshot(store, attempt.execution_snapshot_id)
        assert snapshot is not None
        first_prompt = runtime.execution_requests[-1].system_prompt
        assert snapshot.system_prompt == first_prompt
        assert snapshot.prompt_hash == hashlib.sha256(first_prompt.encode("utf-8")).hexdigest()
        assert snapshot.prompt_hash
        # 完整 prompt 只留在 DB 供执行/审计，默认 Run API 不返回约 35k 的内部提示词。
        run_payload = client.get(f"/api/workbench/runs/{run_id}").json()
        snapshot_payload = run_payload["attempts"][0]["snapshot"]
        assert "system_prompt" not in snapshot_payload
        assert snapshot_payload["prompt_hash"] == snapshot.prompt_hash
        original_snapshot_id = snapshot.id
        original_attempt_id = attempt.id
        original_hash = snapshot.prompt_hash

        # 模拟绕过 Host 写锁的并发/外部写入：执行恢复仍只能读 Snapshot。
        with store.sessions.begin() as session:
            record = session.get(ExpertRecord, expert["id"])
            record.prompt = "PROMPT-B-LIVE"
            record.runtime_revision = record.runtime_revision + 1

        approved = client.post(
            f"/api/workbench/runs/{run_id}/approval",
            json={"decision": "approve"},
        )
        assert approved.status_code == 200, approved.text
        _events(client, run_id, TERMINAL_EVENTS)

        after = _attempt_rows(store, run_id)
        assert len(after) == 1
        assert after[0].id == original_attempt_id
        assert after[0].execution_snapshot_id == original_snapshot_id
        resumed_snapshot = _snapshot(store, after[0].execution_snapshot_id)
        assert resumed_snapshot.prompt_hash == original_hash
        assert resumed_snapshot.system_prompt == first_prompt
        assert runtime.execution_requests[-1].system_prompt == first_prompt
        assert store.get_run(run_id).status == "succeeded"


def test_empty_snapshot_prompt_fails_closed(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = client.post(
            "/api/workbench/conversations",
            json={"title": "空 prompt", "workspace_id": bootstrap["current_workspace_id"]},
        ).json()
        store = app.state.store
        run, _ = store.create_run(
            conversation["id"],
            operation_id("f10-empty-prompt"),
            "short",
        )
        attempt = _attempt_rows(store, run.id)[0]
        snapshot = _snapshot(store, attempt.execution_snapshot_id)
        assert snapshot is not None
        with store.sessions.begin() as session:
            record = session.get(ExecutionSnapshotRecord, snapshot.id)
            record.system_prompt = ""
            record.prompt_hash = ""

        assert client.portal is not None
        client.portal.call(app.state.coordinator.start_run, run.id, "short")
        _events(client, run.id, TERMINAL_EVENTS)
        failed = store.get_run(run.id)
        assert failed.status == "failed"
        assert "execution_snapshot_prompt_missing" in (failed.error or "")


def test_runtime_fake_and_request_reject_empty_snapshot_prompt(settings):
    from runtime_fake import FakeRuntime
    from runtime_request import RuntimeRequest

    with pytest.raises(WorkbenchError) as fake_error:
        FakeRuntime(settings).request_from_run(object(), object(), system_prompt="")
    assert fake_error.value.code == "execution_snapshot_prompt_missing"

    with pytest.raises(WorkbenchError) as request_error:
        RuntimeRequest.from_run(object(), object(), "")
    assert request_error.value.code == "execution_snapshot_prompt_missing"


def test_admission_waits_for_composition_switch_and_uses_target_identity(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        expert = _create_expert(client, prompt="race expert")
        instance = _add_instance(client, workspace_id, expert["id"])
        conversation = _create_workspace_conversation(client, workspace_id)
        _attach(client, conversation["id"], instance["id"])

        admission = app.state.coordinator.admission

        async def scenario():
            conversation_lock = admission.conversation_locks[conversation["id"]]
            await conversation_lock.acquire()
            task = asyncio.create_task(
                admission.admit_run(
                    conversation["id"],
                    operation_id("f10-race"),
                    "short",
                )
            )
            await asyncio.sleep(0.05)
            assert not task.done()
            # 模拟正在持锁的 next_composition 更新先提交；准入必须等锁后重新解析。
            app.state.conversations.update_next_composition(
                conversation["id"],
                {
                    "primary_workspace_expert_id": instance["id"],
                    "participant_workspace_expert_ids": [instance["id"]],
                },
            )
            conversation_lock.release()
            return await asyncio.wait_for(task, timeout=5)

        run, replay = asyncio.run(scenario())
        assert replay is False
        assert run.scope_kind == "workspace_expert"
        assert run.scope_id == instance["id"]
        attempt = _attempt_rows(app.state.store, run.id)[0]
        snapshot = _snapshot(app.state.store, attempt.execution_snapshot_id)
        assert snapshot.working_root == app.state.store.get_workspace(workspace_id).root_path
        app.state.store.transition(run.id, "pending", "cancelled")


def test_snapshot_prompt_hash_mismatch_fails_closed(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = client.post(
            "/api/workbench/conversations",
            json={"title": "hash 不符", "workspace_id": bootstrap["current_workspace_id"]},
        ).json()
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("f10-hash-mismatch"), "short")
        attempt = _attempt_rows(store, run.id)[0]
        snapshot = _snapshot(store, attempt.execution_snapshot_id)
        with store.sessions.begin() as session:
            record = session.get(ExecutionSnapshotRecord, snapshot.id)
            record.prompt_hash = "0" * 64

        assert client.portal is not None
        client.portal.call(app.state.coordinator.start_run, run.id, "short")
        _events(client, run.id, TERMINAL_EVENTS)
        failed = store.get_run(run.id)
        assert failed.status == "failed"
        assert "execution_snapshot_prompt_hash_mismatch" in (failed.error or "")


def test_attach_waits_for_admission_conversation_lock_and_keeps_workspace_run(settings, monkeypatch):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        expert = _create_expert(client, prompt="attach race expert")
        instance = _add_instance(client, workspace_id, expert["id"])
        conversation = _create_workspace_conversation(client, workspace_id)
        admission = app.state.coordinator.admission
        original = admission.locked_runtimes
        entered = asyncio.Event()
        release = asyncio.Event()

        @asynccontextmanager
        async def paused(runtime_ids):
            async with original(runtime_ids):
                entered.set()
                await release.wait()
                yield

        monkeypatch.setattr(admission, "locked_runtimes", paused)

        async def scenario():
            admit_task = asyncio.create_task(
                admission.admit_run(
                    conversation["id"],
                    operation_id("f10-attach-race"),
                    "short",
                )
            )
            await asyncio.wait_for(entered.wait(), timeout=5)
            attach_task = asyncio.create_task(
                app.state.services.conversation_commands.attach_participant(
                    conversation["id"],
                    instance["id"],
                )
            )
            await asyncio.sleep(0.05)
            # attach 必须等准入释放会话锁，不能在组合解析窗口内改写身份。
            assert not attach_task.done()
            release.set()
            run, replay = await asyncio.wait_for(admit_task, timeout=5)
            try:
                await asyncio.wait_for(attach_task, timeout=5)
                attach_error = None
            except WorkbenchError as exc:
                attach_error = exc.code
            return run, replay, attach_error

        run, replay, attach_error = asyncio.run(scenario())
        assert replay is False
        assert run.scope_kind == "workspace"
        # 准入创建 Run 后 attach 才拿到会话锁；活动 Run 使其按既有语义 409。
        assert attach_error == "conversation_busy"
        app.state.store.transition(run.id, "pending", "cancelled")


def test_workspace_expert_active_run_blocks_patch_and_archive(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        expert = _create_expert(client, prompt="workspace expert prompt")
        instance = _add_instance(client, workspace_id, expert["id"])
        conversation = _create_workspace_conversation(client, workspace_id)
        _attach(client, conversation["id"], instance["id"])
        _set_composition(client, conversation["id"], instance["id"])

        run_id = _start_hitl_run(client, conversation["id"])
        store = app.state.store
        assert store.get_run(run_id).status == "waiting_for_approval"
        assert store.has_active_for_expert(expert["id"]) is True

        blocked = client.patch(
            f"/api/workbench/experts/{expert['id']}",
            json={"prompt": "must not change"},
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "expert_busy"

        archived = client.post(f"/api/workbench/experts/{expert['id']}/archive")
        assert archived.status_code == 409, archived.text
        assert archived.json()["error"]["code"] == "expert_busy"

        store.transition(run_id, "waiting_for_approval", "cancelled")


def test_delete_expert_requires_archive_confirmation_and_cleans_direct_state(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_root = Path(bootstrap["workspaces"][0]["root_path"])
        user_file = workspace_root / "f10-user-file.txt"
        user_file.write_text("keep-user-data", encoding="utf-8")

        expert = _create_expert(client, prompt="delete me")
        home = Path(expert["agent_home"])
        (home / "checkpoint.txt").write_text("checkpoint", encoding="utf-8")
        conversation = client.post(
            f"/api/workbench/experts/{expert['id']}/conversations",
            json={"title": "待删除直属会话"},
        ).json()
        run = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("f10-delete-run")},
        )
        assert run.status_code == 202, run.text
        run_id = run.json()["run"]["id"]
        _events(client, run_id, TERMINAL_EVENTS)

        with app.state.store.sessions.begin() as session:
            common = {
                "source_conversation_id": conversation["id"],
                "source_run_id": run_id,
                "actor_kind": "user",
                "actor_id": "local-user",
                "content": "preserved memory",
                "content_hash": hashlib.sha256(b"preserved memory").hexdigest(),
                "revision": 1,
                "review_status": "approved",
                "created_at": "2026-12-10T00:00:00+00:00",
            }
            session.add(
                MemoryCommitRecord(
                    id="memory-workspace-copy",
                    owner_kind="workspace",
                    owner_id=bootstrap["current_workspace_id"],
                    **common,
                )
            )
            session.add(
                MemoryCommitRecord(
                    id="memory-expert-owned",
                    owner_kind="expert",
                    owner_id=expert["id"],
                    **common,
                )
            )

        no_confirm = client.delete(f"/api/workbench/experts/{expert['id']}")
        assert no_confirm.status_code == 422, no_confirm.text
        assert no_confirm.json()["error"]["code"] == "expert_delete_confirmation_required"

        not_archived = client.delete(
            f"/api/workbench/experts/{expert['id']}",
            params={"confirm": "true"},
        )
        assert not_archived.status_code == 409, not_archived.text
        assert not_archived.json()["error"]["code"] == "expert_not_archived"

        assert client.post(f"/api/workbench/experts/{expert['id']}/archive").status_code == 200
        deleted = client.delete(
            f"/api/workbench/experts/{expert['id']}",
            params={"confirm": "true"},
        )
        assert deleted.status_code == 204, deleted.text
        assert client.get(f"/api/workbench/experts/{expert['id']}").status_code == 404
        assert client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").status_code == 404
        assert not home.exists()
        assert user_file.read_text(encoding="utf-8") == "keep-user-data"
        with app.state.store.sessions() as session:
            assert session.get(RunRecord, run_id) is None
            preserved = session.get(MemoryCommitRecord, "memory-workspace-copy")
            assert preserved is not None
            assert preserved.source_conversation_id is None
            assert preserved.source_run_id is None
            assert session.get(MemoryCommitRecord, "memory-expert-owned") is None


def test_expert_quarantine_cleanup_is_retried_on_application_restart(settings, monkeypatch):
    from persistence import expert_service as module

    app = create_test_app(settings)
    home = None
    original_rmtree = module.shutil.rmtree
    failed = False

    def fail_once(path):
        nonlocal failed
        candidate = Path(path)
        if candidate.name.startswith(".deleting-") and not failed:
            failed = True
            raise PermissionError("injected cleanup lock")
        return original_rmtree(path)

    monkeypatch.setattr(module.shutil, "rmtree", fail_once)
    with authorized_client(app) as client:
        expert = _create_expert(client, prompt="retry quarantine cleanup")
        home = Path(expert["agent_home"])
        assert client.post(f"/api/workbench/experts/{expert['id']}/archive").status_code == 200
        response = client.delete(f"/api/workbench/experts/{expert['id']}", params={"confirm": "true"})
        assert response.status_code == 204, response.text
        assert failed is True
        assert not home.exists()
        assert len(tuple(home.parent.glob(".deleting-*"))) == 1

    restarted = create_test_app(settings)
    with authorized_client(restarted):
        pass

    assert not home.exists()
    assert tuple(home.parent.glob(".deleting-*")) == ()


def test_delete_expert_closes_runtime_before_home_quarantine(settings, monkeypatch):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        expert = _create_expert(client, prompt="close before delete")
        home = Path(expert["agent_home"])
        assert client.post(f"/api/workbench/experts/{expert['id']}/archive").status_code == 200
        closed = []

        async def close_runtime(runtime_id):
            home_existed = await asyncio.to_thread(home.exists)
            closed.append({"runtime_id": runtime_id, "home_existed_before_close": home_existed})

        monkeypatch.setattr(app.state.coordinator.runtime, "close_runtime", close_runtime)
        response = client.delete(f"/api/workbench/experts/{expert['id']}", params={"confirm": "true"})

        assert response.status_code == 204, response.text
        assert closed == [{"runtime_id": expert["id"], "home_existed_before_close": True}]
        assert not home.exists()


def test_delete_expert_is_blocked_by_workspace_expert_reference(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        expert = _create_expert(client, prompt="referenced expert")
        instance = _add_instance(client, workspace_id, expert["id"])
        assert client.post(f"/api/workbench/experts/{expert['id']}/archive").status_code == 200

        blocked = client.delete(
            f"/api/workbench/experts/{expert['id']}",
            params={"confirm": "true"},
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "expert_in_use"
        assert Path(expert["agent_home"]).is_dir()

        assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
        assert client.delete(f"/api/workbench/workspace-experts/{instance['id']}").status_code == 204
        deleted = client.delete(
            f"/api/workbench/experts/{expert['id']}",
            params={"confirm": "true"},
        )
        assert deleted.status_code == 204, deleted.text


def test_workspace_delete_detaches_expert_source_without_deleting_expert(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        source_workspace = bootstrap["workspaces"][0]
        source_root = Path(source_workspace["root_path"])
        user_file = source_root / "f10-workspace-file.txt"
        user_file.write_text("keep", encoding="utf-8")
        expert = _create_expert(client, prompt="stable expert")
        expert_home = Path(expert["agent_home"])

        second = client.post(
            "/api/workbench/workspaces",
            json={
                "root_path": str(Path(bootstrap["workspaces"][0]["root_path"]).parent / "f10-second"),
                "name": "第二工作区",
            },
        )
        assert second.status_code == 201, second.text
        second = second.json()
        assert client.post(f"/api/workbench/workspaces/{second['id']}/activate").status_code == 200
        assert client.post(f"/api/workbench/workspaces/{source_workspace['id']}/archive").status_code == 200

        deleted = client.delete(f"/api/workbench/workspaces/{source_workspace['id']}")
        assert deleted.status_code == 204, deleted.text
        with pytest.raises(WorkbenchError) as missing:
            app.state.store.get_workspace(source_workspace["id"])
        assert missing.value.code == "workspace_not_found"
        assert client.get(f"/api/workbench/experts/{expert['id']}").status_code == 200
        record = app.state.store.get_expert(expert["id"])
        assert record.source_workspace_id is None
        assert record.working_root == str(source_root)
        assert record.prompt == "stable expert"
        assert expert_home.is_dir()
        assert user_file.read_text(encoding="utf-8") == "keep"

        # 来源 Workspace 已删除：Expert 直属 Conversation 仍可用 working_root 执行。
        conversation = client.post(
            f"/api/workbench/experts/{expert['id']}/conversations",
            json={"title": "删来源后直属会话"},
        )
        assert conversation.status_code == 200, conversation.text
        conversation = conversation.json()
        response = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("f10-detached-expert-run")},
        )
        assert response.status_code == 202, response.text
        detached_run = response.json()["run"]["id"]
        _events(client, detached_run, TERMINAL_EVENTS)
        detached_snapshot = _snapshot(
            app.state.store,
            _attempt_rows(app.state.store, detached_run)[0].execution_snapshot_id,
        )
        assert app.state.store.get_run(detached_run).status == "succeeded"
        assert detached_snapshot.working_root == str(source_root)
        assert detached_snapshot.workspace_id == ""


NOW = "2026-12-10T00:00:00+00:00"


def test_0028_backfills_legacy_snapshot_prompt_and_single_head(tmp_path):
    from a2ui_projector import A2UIStreamProjector

    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, REVISION_0027)
    base_prompt = "legacy expert prompt"
    prompt = base_prompt + "\n" + A2UIStreamProjector().prompt_snippet

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('ws-legacy', '旧工作区', ?, 'user', ?, ?, ?)",
            (str(tmp_path / "workspace"), NOW, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO workspace_runtime_configs "
            "(id, workspace_id, runtime_id, name, model, prompt, runtime_home, created_at, updated_at) "
            "VALUES ('wrc-legacy', 'ws-legacy', 'runtime-legacy', '默认 Agent', 'model', 'workspace prompt', ?, ?, ?)",
            (str(data_dir / "workspaces" / "ws-legacy" / "runtime"), NOW, NOW),
        )
        connection.execute(
            "INSERT INTO experts "
            "(id, kind, name, prompt, model, agent_home, source_workspace_id, working_root, created_at, updated_at) "
            "VALUES ('expert-legacy', 'custom', '旧专家', ?, 'model', ?, 'ws-legacy', ?, ?, ?)",
            (base_prompt, str(data_dir / "experts" / "expert-legacy"), str(tmp_path / "workspace"), NOW, NOW),
        )
        connection.execute(
            "INSERT INTO conversations "
            "(id, workspace_id, expert_owner_id, title, title_source, created_at, updated_at) "
            "VALUES ('conv-legacy', NULL, 'expert-legacy', '旧会话', 'manual', ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO runs "
            "(id, conversation_id, operation_id, status, seq, workspace_id, runtime_id, scope_kind, scope_id, "
            "model, runtime_revision, config_hash, a2ui_enabled, created_at, updated_at) "
            "VALUES ('run-legacy', 'conv-legacy', 'legacy-op', 'succeeded', 0, 'ws-legacy', "
            "'expert-legacy', 'expert', 'expert-legacy', 'model', 1, 'hash', 1, ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO execution_snapshots "
            "(id, run_id, scope_kind, scope_id, workspace_id, runtime_id, model, config_hash, created_at) "
            "VALUES ('snapshot-legacy', 'run-legacy', 'expert', 'expert-legacy', 'ws-legacy', "
            "'expert-legacy', 'model', 'hash', ?)",
            (NOW,),
        )
        connection.execute(
            "INSERT INTO run_attempts "
            "(id, run_id, execution_snapshot_id, attempt_no, status, created_at, updated_at) "
            "VALUES ('attempt-legacy', 'run-legacy', 'snapshot-legacy', 1, 'succeeded', ?, ?)",
            (NOW, NOW),
        )
        connection.commit()

    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD

    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT system_prompt, prompt_hash FROM execution_snapshots WHERE id = 'snapshot-legacy'"
        ).fetchone()
        assert row is not None
        assert row[0] == prompt
        assert row[1] == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_0028_backfills_all_three_scopes_with_current_a2ui_suffix(tmp_path):
    from a2ui_projector import A2UIStreamProjector

    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, REVISION_0027)
    workspace_root = str((tmp_path / "workspace").resolve())
    suffix = "\n" + A2UIStreamProjector().prompt_snippet

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('ws-three', '三作用域', ?, 'user', ?, ?, ?)",
            (workspace_root, NOW, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO workspace_runtime_configs "
            "(id, workspace_id, runtime_id, name, model, prompt, runtime_home, created_at, updated_at) "
            "VALUES ('wrc-three', 'ws-three', 'runtime-three', '默认 Agent', 'model', 'workspace base', ?, ?, ?)",
            (str(data_dir / "workspaces" / "ws-three" / "runtime"), NOW, NOW),
        )
        connection.execute(
            "INSERT INTO experts "
            "(id, kind, name, prompt, model, agent_home, source_workspace_id, working_root, created_at, updated_at) "
            "VALUES ('expert-three', 'custom', '三作用域专家', 'expert base', 'model', ?, 'ws-three', ?, ?, ?)",
            (str(data_dir / "experts" / "expert-three"), workspace_root, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO workspace_experts "
            "(id, workspace_id, expert_id, expert_revision, config_overrides, runtime_home, created_at, updated_at) "
            "VALUES ('we-three', 'ws-three', 'expert-three', 1, ?, ?, ?, ?)",
            (
                '{"prompt": "instance base"}',
                str(data_dir / "workspaces" / "ws-three" / "runtime" / "participants" / "we-three"),
                NOW,
                NOW,
            ),
        )
        conversations = [
            ("conv-ws", "ws-three", None),
            ("conv-we", "ws-three", None),
            ("conv-ex", None, "expert-three"),
        ]
        for conversation_id, workspace_id, expert_owner_id in conversations:
            connection.execute(
                "INSERT INTO conversations "
                "(id, workspace_id, expert_owner_id, title, title_source, created_at, updated_at) "
                "VALUES (?, ?, ?, '回填', 'manual', ?, ?)",
                (conversation_id, workspace_id, expert_owner_id, NOW, NOW),
            )
        runs = [
            ("run-ws", "conv-ws", "workspace", "ws-three"),
            ("run-we", "conv-we", "workspace_expert", "we-three"),
            ("run-ex", "conv-ex", "expert", "expert-three"),
        ]
        for run_id, conversation_id, scope_kind, scope_id in runs:
            connection.execute(
                "INSERT INTO runs "
                "(id, conversation_id, operation_id, status, seq, workspace_id, runtime_id, scope_kind, scope_id, "
                "model, runtime_revision, config_hash, a2ui_enabled, created_at, updated_at) "
                "VALUES (?, ?, ?, 'succeeded', 0, 'ws-three', ?, ?, ?, 'model', 1, 'hash', 1, ?, ?)",
                (run_id, conversation_id, "op-" + run_id, scope_id, scope_kind, scope_id, NOW, NOW),
            )
        snapshots = [
            ("snap-ws", "run-ws", "workspace", "ws-three"),
            ("snap-we", "run-we", "workspace_expert", "we-three"),
            ("snap-ex", "run-ex", "expert", "expert-three"),
        ]
        for snapshot_id, run_id, scope_kind, scope_id in snapshots:
            connection.execute(
                "INSERT INTO execution_snapshots "
                "(id, run_id, scope_kind, scope_id, workspace_id, runtime_id, model, config_hash, "
                "a2ui_enabled, created_at) "
                "VALUES (?, ?, ?, ?, 'ws-three', ?, 'model', 'hash', 1, ?)",
                (snapshot_id, run_id, scope_kind, scope_id, scope_id, NOW),
            )
        connection.commit()

    run_migrations(database_url, "head")
    expected = {
        "snap-ws": "workspace base" + suffix,
        "snap-we": "instance base" + suffix,
        "snap-ex": "expert base" + suffix,
    }
    with sqlite3.connect(database) as connection:
        rows = {
            row[0]: (row[1], row[2])
            for row in connection.execute("SELECT id, system_prompt, prompt_hash FROM execution_snapshots ORDER BY id")
        }
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    for snapshot_id, prompt in expected.items():
        assert rows[snapshot_id][0] == prompt
        assert rows[snapshot_id][1] == hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def test_workspace_expert_admission_holds_owner_expert_lock(settings, monkeypatch):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        expert = _create_expert(client, prompt="lock expert")
        instance = _add_instance(client, workspace_id, expert["id"])
        conversation = _create_workspace_conversation(client, workspace_id)
        _attach(client, conversation["id"], instance["id"])
        _set_composition(client, conversation["id"], instance["id"])

        admission = app.state.coordinator.admission
        original = admission.locked_runtimes
        seen: list[set[str]] = []

        @asynccontextmanager
        async def recording(runtime_ids):
            seen.append(set(runtime_ids))
            async with original(runtime_ids) as value:
                yield value

        monkeypatch.setattr(admission, "locked_runtimes", recording)
        response = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("f10-lock")},
        )
        assert response.status_code == 202, response.text
        _events(client, response.json()["run"]["id"], TERMINAL_EVENTS)
        assert seen
        assert {expert["id"], instance["id"]} <= seen[0]
