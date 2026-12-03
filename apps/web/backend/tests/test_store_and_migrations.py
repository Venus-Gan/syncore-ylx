from __future__ import annotations

from db_models import RunRecord
from migrations_runner import run_migrations
from store import WorkbenchStore


def test_migrations_are_repeatable_and_active_runs_are_interrupted(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    run_migrations(database_url)
    run_migrations(database_url)
    store = WorkbenchStore(database_url)
    profile, conversation = store.ensure_default("deepseek-chat", tmp_path)
    with store.sessions.begin() as session:
        run = RunRecord(
            conversation_id=conversation.id,
            operation_id="restart-12345678",
            status="running",
        )
        session.add(run)
        session.flush()
        run_id = run.id

    assert store.interrupt_active_runs() == 1
    recovered = store.get_run(run_id)
    assert recovered.status == "interrupted"
    assert store.interrupt_active_runs() == 0


def test_profile_cannot_change_while_run_is_active(tmp_path):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    profile, conversation = store.ensure_default("deepseek-chat", tmp_path)
    run, replay = store.create_run(conversation.id, "profile-12345678", "hello")
    assert replay is False
    try:
        store.update_profile(profile.id, None, "new prompt")
    except Exception as exc:
        assert getattr(exc, "code", None) == "profile_busy"
    else:
        raise AssertionError("活动 Run 不应允许更新 Profile")
    store.set_run_status(run.id, "cancelled")
    updated = store.update_profile(profile.id, None, "new prompt")
    assert updated.prompt == "new prompt"
