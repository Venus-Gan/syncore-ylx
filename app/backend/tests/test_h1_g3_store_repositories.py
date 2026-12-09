from __future__ import annotations

from store import WorkbenchStore


def test_workspace_repository_keeps_transaction_ownership_with_facade(tmp_path):
    from persistence.repositories.workspace import WorkspaceRepository

    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    repository = WorkspaceRepository()

    with store.sessions.begin() as session:
        workspace = repository.ensure(session, tmp_path / "project", "项目")
    with store.sessions() as session:
        assert repository.get_by_root(session, tmp_path / "project").id == workspace.id

    with store.sessions.begin() as session:
        repository.ensure(session, tmp_path / "rolled-back", "回滚")
        session.rollback()
    with store.sessions() as session:
        assert repository.get_by_root(session, tmp_path / "rolled-back") is None


def test_run_and_event_repositories_preserve_state_and_sequence_semantics(tmp_path):
    import pytest
    from sqlalchemy import select

    from db_models import ConversationRecord, LegacyProfileRecord, RunEventRecord, RunRecord
    from errors import ConflictError
    from persistence.repositories.run import EventRepository, RunRepository

    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'run.db').as_posix()}")
    store.create_all()
    workspace = store.ensure_workspace(tmp_path / "run-project", "项目")
    with store.sessions.begin() as session:
        legacy_profile = LegacyProfileRecord(
            workspace_id=workspace.id,
            name="默认专家",
            model="deepseek-chat",
            prompt="prompt",
            agent_home=str(tmp_path / "agent"),
        )
        session.add(legacy_profile)
        session.flush()
        conversation = ConversationRecord(legacy_profile_id=legacy_profile.id, title="会话")
        session.add(conversation)
        session.flush()
        run = RunRecord(conversation_id=conversation.id, operation_id="operation-1", status="pending")
        session.add(run)
        session.flush()
        run_id = run.id

    events = EventRepository()
    with store.sessions.begin() as session:
        first = events.append(session, run_id, "run.started", {"step": 1})
        session.rollback()
    with store.sessions.begin() as session:
        first = events.append(session, run_id, "run.started", {"step": 1})
        second = events.append(session, run_id, "message.delta", {"text": "hi"})
    assert first[0] == 1
    assert second[0] == 2
    with store.sessions() as session:
        stored = list(session.scalars(select(RunEventRecord).order_by(RunEventRecord.seq)))
    assert [event.seq for event in stored] == [1, 2]

    with store.sessions.begin() as session:
        running = RunRepository().transition(session, run_id, "pending", "running")
    assert running.status == "running"
    with pytest.raises(ConflictError) as conflict, store.sessions.begin() as session:
        RunRepository().transition(session, run_id, "running", "pending")
    assert conflict.value.code == "run_status_conflict"


def test_conversation_repository_owns_messages_and_archive_visibility(tmp_path):
    from db_models import LegacyProfileRecord, RunRecord
    from persistence.repositories.conversation import ConversationRepository

    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'conversation.db').as_posix()}")
    store.create_all()
    workspace = store.ensure_workspace(tmp_path / "conversation-project", "项目")
    with store.sessions.begin() as session:
        legacy_profile = LegacyProfileRecord(
            workspace_id=workspace.id,
            name="默认专家",
            model="deepseek-chat",
            prompt="prompt",
            agent_home=str(tmp_path / "agent"),
        )
        session.add(legacy_profile)
        session.flush()
        profile_id = legacy_profile.id

    repository = ConversationRepository()
    with store.sessions.begin() as session:
        conversation = repository.create(session, profile_id, "讨论")
        run = RunRecord(conversation_id=conversation.id, operation_id="a2ui-operation", status="running")
        session.add(run)
        session.flush()
        message = repository.add_message(session, conversation.id, run.id, "user", "你好")
        surface = repository.add_a2ui(session, conversation.id, run.id, "surface-1", {"kind": "table"})
        conversation_id = conversation.id
    assert message.conversation_id == conversation_id
    assert surface.surface_id == "surface-1"

    with store.sessions.begin() as session:
        conversation = repository.get(session, conversation_id)
        conversation.archived_at = "2026-12-09T00:00:00+00:00"
    with store.sessions() as session:
        assert repository.list_for_owner(session, workspace_id=legacy_profile.workspace_id) == []
        assert [message.content for message in repository.messages(session, conversation_id)] == ["你好"]
        assert [message.surface_id for message in repository.a2ui_messages(session, conversation_id)] == ["surface-1"]


def test_approval_repository_claims_pending_record_once(tmp_path):
    import pytest

    from errors import WorkbenchError
    from persistence.repositories.approval import ApprovalRepository

    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'approval.db').as_posix()}")
    store.create_all()
    legacy_profile, conversation = store.ensure_default("deepseek-chat", tmp_path / "approval-workspace")
    run, _ = store.create_run(conversation.id, "approval-operation", "写文件")
    event = {
        "type": "hitl_required",
        "approval_id": "approval-1",
        "action": "write_file",
        "title": "允许写入？",
        "description": "确认文件写入。",
        "internal": {
            "type": "hitl_required",
            "request": {
                "id": "approval-1",
                "action_requests": [
                    {
                        "name": "write_file",
                        "args": {"file_path": "/notes.txt", "content": "body"},
                        "description": "write requested",
                    }
                ],
                "review_configs": [{"action_name": "write_file", "allowed_decisions": ["approve", "reject"]}],
            },
        },
    }
    repository = ApprovalRepository()
    with store.sessions.begin() as session:
        payload = repository.create_pending(session, run, event)
    assert payload["approval_id"] == "approval-1"
    assert store.get_run(run.id).status == "waiting_for_approval"

    with store.sessions.begin() as session:
        assert repository.claim(session, run.id, "approve") == "approval-1"
    with pytest.raises(WorkbenchError) as consumed, store.sessions.begin() as session:
        repository.claim(session, run.id, "approve")
    assert consumed.value.code == "approval_not_pending"


def test_artifact_repository_persists_metadata_for_legacy_profile_and_run(tmp_path):
    from persistence.repositories.artifact import ArtifactRepository

    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'artifact.db').as_posix()}")
    store.create_all()
    legacy_profile, conversation = store.ensure_default("deepseek-chat", tmp_path / "artifact-workspace")
    run, _ = store.create_run(conversation.id, "artifact-operation", "生成文件")
    repository = ArtifactRepository()
    with store.sessions.begin() as session:
        artifact = repository.save(
            session,
            run,
            legacy_profile.id,
            "报告",
            "artifacts/report.txt",
            "text/plain",
            12,
            root_kind="workspace",
            content_hash="a" * 64,
        )
        artifact_id = artifact.id
    with store.sessions() as session:
        records = repository.list_for_legacy_profile(session, legacy_profile.id)
    assert [record.id for record in records] == [artifact_id]
    assert records[0].root_kind == "workspace"
    assert records[0].content_hash == "a" * 64
