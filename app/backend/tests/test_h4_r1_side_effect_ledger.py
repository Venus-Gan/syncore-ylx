"""#20 Shell SideEffectRecord：逐调用账本、状态迁移与逐项对账。"""

from __future__ import annotations

import pytest
from sqlalchemy import inspect
from test_h3_shell_approval_persistence import _context, _request, _store_run
from test_h4_r1_shell_side_effect_windows import _host, _release_before_spawn

from composition.host_shell import HostShellError
from contract_gate import initialize_empty_contract
from domain.side_effect import (
    SideEffectError,
    SideEffectSettlement,
    assert_side_effect_transition,
    side_effect_id,
    terminal_side_effect_outcome,
)
from errors import ConflictError
from execution.fake import FakeExecutionScenario
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0033
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from store import WorkbenchStore


def test_side_effect_status_machine_is_closed():
    for current, target in (
        ("accepted", "started"),
        ("started", "completed"),
        ("started", "failed"),
        ("started", "unknown"),
    ):
        assert_side_effect_transition(current, target)
    for current, target in (
        ("accepted", "completed"),
        ("accepted", "failed"),
        ("accepted", "unknown"),
        ("started", "accepted"),
        ("started", "started"),
        ("failed", "completed"),
        ("completed", "started"),
        ("failed", "unknown"),
        ("unknown", "completed"),
    ):
        with pytest.raises(SideEffectError) as caught:
            assert_side_effect_transition(current, target)
        assert caught.value.code == "side_effect_transition_invalid"


def test_terminal_outcome_never_treats_cancel_as_stopped_side_effect():
    assert terminal_side_effect_outcome({"exit_code": 0}) == ("completed", None)
    assert terminal_side_effect_outcome({"exit_code": 2}) == ("failed", None)
    # 调用方收到取消时，后端可能已确认进程正常退出。
    for code, status in ((0, "completed"), (7, "failed")):
        assert terminal_side_effect_outcome(
            {"exit_code": code, "cancelled": False, "error": "execution_cancelled"}
        ) == (status, None)
    # 取消或超时缺少退出码时不能声称副作用已停止，也不能声称已成功。
    assert terminal_side_effect_outcome({"exit_code": None, "cancelled": True}) == (
        "unknown",
        "cancelled_without_exit_code",
    )
    assert terminal_side_effect_outcome({"exit_code": None, "timed_out": True}) == (
        "unknown",
        "timed_out_without_exit_code",
    )
    assert terminal_side_effect_outcome({"exit_code": None}) == ("unknown", "exit_code_missing")
    assert terminal_side_effect_outcome({"exit_code": 1, "unknown_side_effects": True}) == (
        "unknown",
        "runtime_reported_unknown_side_effects",
    )
    assert terminal_side_effect_outcome({"exit_code": 0, "error": "execution_terminal_missing"}) == (
        "unknown",
        "execution_terminal_missing",
    )


def test_side_effect_id_is_deterministic_per_call():
    first = side_effect_id("run-1", "attempt-1", "tool-1")
    assert first == side_effect_id("run-1", "attempt-1", "tool-1")
    assert first != side_effect_id("run-1", "attempt-2", "tool-1")
    assert first.startswith("se-") and len(first) <= 32


@pytest.mark.asyncio
async def test_accept_start_finish_records_real_evidence(tmp_path):
    store, run, _, host, _ = _host(tmp_path, FakeExecutionScenario(exit_code=2))
    context = host.context_for_run(run.id, "evidence")
    request = _request(context)
    host.request_approval(request, context)
    [accepted] = store.side_effects_for_run(run.id)
    assert accepted["status"] == "accepted"
    assert accepted["run_id"] == run.id
    assert accepted["attempt_id"] == context.attempt_id
    assert accepted["tool_call_id"] == context.tool_call_id
    assert accepted["scope_kind"] == context.scope.kind
    assert accepted["scope_id"] == context.scope.id
    assert accepted["config_hash"] == context.snapshot.config_hash
    assert accepted["runtime_revision"] == context.snapshot.runtime_revision
    assert accepted["action_summary"]
    assert accepted["accepted_at"] and accepted["started_at"] is None

    host.approve(request, context)
    await host.execute(request, context)
    [finished] = store.side_effects_for_run(run.id)
    assert finished["started_at"] and finished["ended_at"]
    assert finished["status"] == "failed"
    assert finished["result_summary"]["exit_code"] == 2
    [start] = [event for event in store.durable_events(run.id, 0) if event.type == "tool.started"]
    execution_id = start.payload["execution_id"]
    assert f"execution:{execution_id}" in finished["evidence_refs"]
    assert f"tool.result:{execution_id}" in finished["evidence_refs"]
    with pytest.raises(HostShellError):
        await host.execute(request, context)
    assert store.side_effects_for_run(run.id) == [finished]


def test_each_shell_call_keeps_its_own_unknown_until_reconciled(tmp_path):
    store, run, _grant = _store_run(tmp_path)
    first = _context(store, run, tool_call_id="tool-a")
    second = _context(store, run, tool_call_id="tool-b")
    _release_before_spawn(store, first)
    _release_before_spawn(store, second)
    store.transition(run.id, "pending", "cancelled")

    rows = store.side_effects_for_run(run.id)
    assert sorted(row["status"] for row in rows) == ["unknown", "unknown"]
    assert store.attempt_unknown_side_effects(first.attempt_id) is True

    settled = store.settle_side_effect(
        rows[0]["id"],
        run_id=run.id,
        settlement=SideEffectSettlement("reviewer", "no_effect", "仅查看目录"),
    )
    assert settled["settlement"]["actor"] == "reviewer"
    assert settled["settlement"]["result"] == "no_effect"
    assert settled["status"] == "unknown"
    # 逐项结算：另一条 unknown 仍然阻塞重试，不再一次清空整个 Attempt。
    assert store.attempt_unknown_side_effects(first.attempt_id) is True
    with pytest.raises(ConflictError) as caught:
        store.settle_side_effect(
            rows[0]["id"], run_id=run.id, settlement=SideEffectSettlement("reviewer", "handled", None)
        )
    assert caught.value.code == "side_effect_already_settled"

    store.settle_side_effect(
        rows[1]["id"], run_id=run.id, settlement=SideEffectSettlement("reviewer", "handled", "已手工回滚")
    )
    assert store.attempt_unknown_side_effects(first.attempt_id) is False


def test_legacy_attempt_without_per_call_rows_keeps_aggregate_unknown(tmp_path):
    store, run, _grant = _store_run(tmp_path)
    context = _context(store, run)
    store.transition(run.id, "pending", "interrupted", unknown_side_effects=True)
    # 旧数据没有逐调用明细：保留原 unknown 与旧的一次性结算语义。
    assert store.side_effects_for_run(run.id) == []
    assert store.attempt_unknown_side_effects(context.attempt_id) is True
    store.settle_unknown_side_effects(run.id, actor="reviewer", result="no_effect", note=None)
    assert store.attempt_unknown_side_effects(context.attempt_id) is False


def test_0034_side_effect_migration_is_additive_and_downgrade_guarded(tmp_path):
    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0033)
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("deepseek-chat", tmp_path / "workspace")
        assert "side_effects" not in inspect(store.engine).get_table_names()
        conversation = store.list_conversations()[0]
        old, _ = store.create_run(conversation.id, "old-unknown-12345678", "before 0034")
        with store.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE runs SET status='interrupted' WHERE id=?", (old.id,))
            connection.exec_driver_sql(
                "UPDATE run_attempts SET status='interrupted', unknown_side_effects=1 WHERE run_id=?",
                (old.id,),
            )
        run_migrations(url, "head")
        run_migrations(url, "head")
        assert store.side_effects_for_run(old.id) == []
        assert store.get_run_with_attempts(old.id)._attempts[0].unknown_side_effects
        with store.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA integrity_check").scalar_one() == "ok"
            assert not connection.exec_driver_sql("PRAGMA foreign_key_check").all()
        assert current_migration_revision(url) == FUNCTIONAL_HEAD != REVISION_0033
        columns = {item["name"] for item in inspect(store.engine).get_columns("side_effects")}
        assert {
            "id",
            "run_id",
            "attempt_id",
            "invocation_id",
            "tool_call_id",
            "tool",
            "action_hash",
            "action_summary",
            "scope_kind",
            "scope_id",
            "idempotency_key",
            "status",
            "accepted_at",
            "started_at",
            "ended_at",
            "result_summary",
            "config_hash",
            "runtime_revision",
            "unknown_reason",
            "evidence_refs",
            "settlement",
        } <= columns
        indexes = {item["name"] for item in inspect(store.engine).get_indexes("side_effects")}
        assert {
            "ix_side_effects_run_id",
            "ix_side_effects_attempt_id",
            "ix_side_effects_status",
            "ix_side_effects_open_run",
        } <= indexes
        with store.engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT COUNT(*) FROM side_effects").scalar_one() == 0
        conversation = store.list_conversations()[0]
        run, _ = store.create_run(conversation.id, "side-effect-downgrade-12345678", "hello")
        context = store.shell_context_for_approval(run.id, "tool-guard")
        store.create_shell_approval(_request(context), context)
        with pytest.raises(RuntimeError, match="0034_downgrade_requires_review"):
            downgrade_migrations(url, REVISION_0033)
        with store.engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM side_effects")
        downgrade_migrations(url, REVISION_0033)
        assert "side_effects" not in inspect(store.engine).get_table_names()
    finally:
        store.engine.dispose()


def test_0034_partial_ddl_restores_0033_backup_then_upgrades(tmp_path):
    import sqlite3

    from sqlalchemy.exc import OperationalError

    from backup import backup_host_database, restore_backup, verify_backup

    database = tmp_path / "workbench.db"
    url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0033)
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("model", tmp_path / "workspace")
        run, _ = store.create_run(store.list_conversations()[0].id, "before-0034-12345678", "legacy")
    finally:
        store.engine.dispose()
    with sqlite3.connect(database) as db:
        db.execute("UPDATE runs SET status='interrupted' WHERE id=?", (run.id,))
        db.execute("UPDATE run_attempts SET status='interrupted', unknown_side_effects=1 WHERE run_id=?", (run.id,))
    backup = backup_host_database(database, tmp_path / "backups")
    verify_backup(backup.backup_dir)
    # 在备份后制造同名索引冲突，0034 建表和首个索引后再失败。
    with sqlite3.connect(database) as db:
        db.execute("CREATE INDEX ix_side_effects_attempt_id ON runs(id)")
    with pytest.raises(OperationalError, match="ix_side_effects_attempt_id already exists"):
        run_migrations(url, FUNCTIONAL_HEAD)
    assert current_migration_revision(url) == REVISION_0033
    with sqlite3.connect(database) as db:
        assert "ix_side_effects_run_id" in {i[1] for i in db.execute("PRAGMA index_list(side_effects)")}
    recovered = restore_backup(backup.backup_dir, target_dir=tmp_path / "restored")
    copy_url = f"sqlite:///{recovered.database_path.as_posix()}"
    assert current_migration_revision(copy_url) == REVISION_0033
    for _ in range(2):
        run_migrations(copy_url, FUNCTIONAL_HEAD)
        assert current_migration_revision(copy_url) == FUNCTIONAL_HEAD
        with sqlite3.connect(recovered.database_path) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("SELECT count(*) FROM side_effects").fetchone() == (0,)
            assert db.execute("SELECT unknown_side_effects FROM run_attempts WHERE run_id=?", (run.id,)).fetchone() == (
                1,
            )
            assert "ix_side_effects_open_run" in {i[1] for i in db.execute("PRAGMA index_list(side_effects)")}
