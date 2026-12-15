from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sys
from dataclasses import replace

import pytest
from conftest import TOKEN_HEADER_NAME, authorized_client, create_test_app
from sqlalchemy import select
from test_h2_f06_workspace_expert_main_switch import _add_instance, _attach, _composition, _create_expert
from test_h2_ticket07_expert_api import _seed_expert_conversation
from test_h3_spool_persistence import make_request

from application.runs.journal import EventJournal
from application.runs.record_execution import execute_tool
from db_models import ArtifactRecord, ExecutionSnapshotRecord, RunEventRecord
from domain.execution import OutputPolicy

pytestmark = pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bwrap"), reason="需要 Linux bwrap")


def _execute(client, size=65537, conversation_id=None, *, policy=None, exit_code=7):
    from execution.bwrap import BwrapExecutionBackend

    store = client.app.state.store
    request = replace(
        make_request(store, conversation_id),
        command=rf"printf '\377\000'; head -c {size - 3} /dev/zero; printf Z; "
        f"printf private-output >&2; exit {exit_code}",
    )

    async def run():
        backend = BwrapExecutionBackend(output_policy=policy)
        try:
            return await execute_tool(
                request, backend=backend, journal=EventJournal(store, snapshot_provider=lambda _: {})
            )
        finally:
            await backend.close()

    summary = asyncio.run(run())
    assert summary["exit_code"] == exit_code and "private-output" not in str(summary)
    stdout, stderr = summary["artifact_ids"]
    return request, store.get_run(request.run_id).conversation_id, stdout, stderr


def _get(client, artifact_id, conversation_id=None, **params):
    if conversation_id is not None:
        params["conversation_id"] = conversation_id
    return client.get(f"/api/workbench/artifacts/{artifact_id}", params=params)


@pytest.mark.parametrize("size", [65535, 65536, 65537])
def test_download_binary_pages_survive_restart(settings, size):
    with authorized_client(create_test_app(settings)) as client:
        _, owner, stdout, stderr = _execute(client, size)
        assert _get(client, stdout).status_code == 403
        assert _get(client, stdout, offset=0).status_code == 403
        raw = b"\xff" + bytes(size - 2) + b"Z"
        complete = _get(client, stdout, owner)
        assert complete.status_code == 200 and complete.content == raw
        assert complete.headers["content-type"] == "application/octet-stream"
        assert complete.headers["content-disposition"] == 'attachment; filename="stdout.bin"'
        assert complete.headers["cache-control"] == "no-store"
    with authorized_client(create_test_app(settings)) as client:
        first = _get(client, stdout, owner, offset=0)
        assert first.status_code == 200 and first.content == raw[:65536]
        assert first.headers["x-artifact-size"] == str(size)
        assert _get(client, stdout, owner, limit=1).content == raw[:1]
        assert _get(client, stdout, owner, offset=size - 1, limit=65536).content == b"Z"
        assert _get(client, stdout, owner, offset=size, limit=1).content == b""
        assert _get(client, stderr, owner).content == b"private-output"


def _denied(client, artifact_id, conversation_id):
    for params in ({}, {"offset": 0, "limit": 1}):
        response = _get(client, artifact_id, conversation_id, **params)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "artifact_forbidden"
        assert str(client.app.state.store.data_dir) not in response.text and "private-output" not in response.text


def test_spool_requires_local_token_exact_conversation_and_unique_owner(client, tmp_path):
    store = client.app.state.store
    request, owner, stdout, _ = _execute(client)
    workspace_id = request.scope.workspace_id
    same_workspace = store.create_conversation(workspace_id, "another")
    _, other = store.ensure_default("model", tmp_path / "other")
    expert_id, _, expert = _seed_expert_conversation(store, workspace_id)
    for foreign in (None, "", "../bad", same_workspace.id, other.id, expert):
        _denied(client, stdout, foreign)
    assert _get(client, stdout, owner).status_code == 200
    with store.sessions.begin() as session:
        item = session.get(ArtifactRecord, stdout)
        item.workspace_id = None
        item.expert_owner_id = expert_id
    _denied(client, stdout, owner)
    _denied(client, stdout, expert)
    del client.headers[TOKEN_HEADER_NAME]
    assert _get(client, stdout, owner).status_code == 401


def test_expert_cannot_be_replaced_by_source_workspace_or_another_expert(client):
    store = client.app.state.store
    workspace = store.list_conversations()[0]
    _, _, expert = _seed_expert_conversation(store, workspace.workspace_id)
    _, _, other = _seed_expert_conversation(store, workspace.workspace_id)
    request, owner, _, stderr = _execute(client, conversation_id=expert)
    assert request.scope.kind == "expert" and owner == expert
    assert _get(client, stderr, owner, offset=8, limit=6).content == b"output"
    for foreign in (workspace.id, other):
        _denied(client, stderr, foreign)


def test_workspace_expert_uses_its_own_runtime_home_and_stored_not_observed_size(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    expert = _create_expert(client)
    instance = _add_instance(client, conversation.workspace_id, expert["id"])["id"]
    _attach(client, conversation.id, instance)
    assert _composition(client, conversation.id, instance, [instance]).status_code == 200
    request, owner, stdout, _ = _execute(
        client, conversation_id=conversation.id, policy=OutputPolicy(spool_bytes_per_stream=37), exit_code=0
    )
    assert request.scope.kind == "workspace_expert" and request.scope.id == instance
    complete = _get(client, stdout, owner)
    assert complete.content == b"\xff" + bytes(36)
    assert complete.headers["x-artifact-size"] == "37"
    assert _get(client, stdout, owner, offset=38).status_code == 416
    _denied(client, stdout, store.create_conversation(None, "expert", expert_owner_id=expert["id"]).id)


def test_invalid_pages_and_unknown_ids_do_not_fall_back_to_full_download(client):
    _, owner, stdout, _ = _execute(client)
    for query in ({"offset": -1}, {"offset": 2**63}, {"limit": 0}, {"limit": 65537}, {"limit": "abc"}):
        assert _get(client, stdout, owner, **query).status_code == 422
    assert _get(client, stdout, owner, offset=65538).status_code == 416
    for invalid in ("not-an-id", "a" * 33, "..%2Foutside", "%00", "A" * 32):
        response = _get(client, invalid, owner)
        assert response.status_code == 404 and str(client.app.state.store.data_dir) not in response.text


def test_ordinary_files_are_compatible_but_cannot_alias_managed_outputs(client):
    store = client.app.state.store
    request, owner, _, stderr = _execute(client)
    run = store.get_run(request.run_id)
    relative = f"execution_spool/{hashlib.sha256(request.attempt_id.encode()).hexdigest()}/{stderr}"
    forged = store.save_artifact(run, run.runtime_id, "alias", relative, "application/octet-stream", 14)
    assert _get(client, forged.id).status_code == 403
    assert _get(client, forged.id, owner).status_code == 403
    real = request.scope.working_root / relative
    real.parent.mkdir(parents=True)
    real.write_bytes(b"ordinary")
    normal = store.save_artifact(run, run.runtime_id, "file", relative, "text/plain", 8, root_kind="workspace")
    assert _get(client, normal.id).content == b"ordinary"
    assert _get(client, normal.id, owner).content == b"ordinary"
    assert _get(client, normal.id, owner, limit=1).status_code == 416


def test_ordinary_download_rejects_hard_link_to_managed_output(client):
    store = client.app.state.store
    request, owner, _, stderr = _execute(client)
    run = store.get_run(request.run_id)
    attempt = hashlib.sha256(request.attempt_id.encode()).hexdigest()
    spool = request.scope.runtime_home / "execution_spool" / attempt / stderr
    alias = request.scope.working_root / "report.txt"
    os.link(spool, alias)
    item = store.save_artifact(run, run.runtime_id, alias.name, alias.name, "text/plain", 14, root_kind="workspace")
    for conversation_id in (None, owner):
        denied = _get(client, item.id, conversation_id)
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "artifact_forbidden"
        assert "private-output" not in denied.text and str(alias) not in denied.text


def test_ordinary_download_rejects_hard_link_to_unregistered_managed_spool(client):
    store = client.app.state.store
    request, owner, _, _ = _execute(client)
    run = store.get_run(request.run_id)
    attempt = hashlib.sha256(b"unregistered-attempt").hexdigest()
    spool = request.scope.runtime_home / "execution_spool" / attempt / ("c" * 32)
    spool.parent.mkdir(parents=True, exist_ok=True)
    spool.write_bytes(b"orphan")
    alias = request.scope.working_root / "orphan.txt"
    os.link(spool, alias)
    item = store.save_artifact(run, run.runtime_id, alias.name, alias.name, "text/plain", 6, root_kind="workspace")
    for conversation_id in (None, owner):
        denied = _get(client, item.id, conversation_id)
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "artifact_forbidden"
        assert "orphan" not in denied.text and str(alias) not in denied.text


def test_ordinary_hard_link_is_not_matched_by_symlinked_spool(client):
    store = client.app.state.store
    request, _, _, _ = _execute(client)
    run = store.get_run(request.run_id)
    normal = request.scope.working_root / "report.txt"
    normal.write_bytes(b"body")
    alias = request.scope.working_root / "report-link.txt"
    os.link(normal, alias)
    attempt = hashlib.sha256(b"symlinked-spool").hexdigest()
    symlink = request.scope.runtime_home / "execution_spool" / attempt / ("d" * 32)
    symlink.parent.mkdir(parents=True, exist_ok=True)
    symlink.symlink_to(normal)
    item = store.save_artifact(run, run.runtime_id, alias.name, alias.name, "text/plain", 4, root_kind="workspace")
    response = _get(client, item.id)
    assert response.status_code == 200 and response.content == b"body"


def test_durable_correlation_and_immutable_runtime_root_are_required(client):
    store = client.app.state.store
    request, owner, stdout, _ = _execute(client)
    for field, replacement in (
        ("execution_id", "other"),
        ("tool_call_id", "other"),
        ("attempt_id", None),
        ("stream", "stderr"),
        ("relative_path", "../../private-output"),
        ("content_hash", "a" * 64),
        ("size", 7),
    ):
        with store.sessions.begin() as session:
            item = session.get(ArtifactRecord, stdout)
            original = getattr(item, field)
            setattr(item, field, replacement)
        _denied(client, stdout, owner)
        with store.sessions.begin() as session:
            setattr(session.get(ArtifactRecord, stdout), field, original)
    with store.sessions.begin() as session:
        snapshot = session.get(ExecutionSnapshotRecord, request.execution_snapshot_id)
        snapshot.runtime_home += "/../runtime"
    _denied(client, stdout, owner)
    with store.sessions.begin() as session:
        snapshot = session.get(ExecutionSnapshotRecord, request.execution_snapshot_id)
        snapshot.runtime_home = str(request.scope.runtime_home)
        terminal = session.scalars(
            select(RunEventRecord).where(
                RunEventRecord.run_id == request.run_id,
                RunEventRecord.attempt_id == request.attempt_id,
                RunEventRecord.type == "tool.failed",
                RunEventRecord.payload["execution_id"].as_string() == request.execution_id,
            )
        ).one()
        terminal.payload = {**terminal.payload, "tool_call_id": "other"}
    _denied(client, stdout, owner)


def test_spool_links_replacement_and_out_of_page_tampering_are_denied(client, tmp_path, monkeypatch):
    request, owner, stdout, _ = _execute(client)
    directory = request.scope.runtime_home / "execution_spool" / hashlib.sha256(request.attempt_id.encode()).hexdigest()
    target = directory / stdout
    private = tmp_path / "private-output"
    target.rename(private)
    _denied(client, stdout, owner)
    target.symlink_to(private)
    _denied(client, stdout, owner)
    target.unlink()
    os.link(private, target)
    _denied(client, stdout, owner)
    target.unlink()
    target.write_bytes(private.read_bytes()[:-1] + b"X")
    target.chmod(0o600)
    _denied(client, stdout, owner)
    private.replace(target)
    moved = directory.rename(tmp_path / "moved")
    directory.symlink_to(moved, target_is_directory=True)
    _denied(client, stdout, owner)
    directory.unlink()
    moved.rename(directory)
    assert _get(client, stdout, owner, limit=1).content == b"\xff"
    original_read = os.read

    def replace_during_read(fd, size):
        chunk = original_read(fd, size)
        if size == 65536 and not private.exists() and chunk.startswith(b"\xff"):
            target.rename(private)
            target.write_bytes(private.read_bytes())
            target.chmod(0o600)
        return chunk

    monkeypatch.setattr(os, "read", replace_during_read)
    assert _get(client, stdout, owner, limit=1).status_code == 403
    assert private.exists()
