from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest
from conftest import authorized_client, create_test_app
from test_h3_spool_persistence import make_request

from db_models import ArtifactRecord
from domain.execution import ProcessResult, SpoolMetadata
from execution.spool import ExecutionSpool

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="受管 spool 删除依赖 POSIX 目录语义")


def _attempt_dir(request) -> Path:
    return request.scope.runtime_home / "execution_spool" / hashlib.sha256(request.attempt_id.encode()).hexdigest()


def _spool_path(request, artifact_id: str, data: bytes) -> Path:
    root = request.scope.runtime_home / "execution_spool"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    path = _attempt_dir(request) / artifact_id
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.write_bytes(data)
    path.chmod(0o600)
    return path


def _publish(store, request, artifact_id: str, data: bytes) -> Path:
    path = _spool_path(request, artifact_id, data)
    meta = SpoolMetadata("stdout", len(data), len(data), False, hashlib.sha256(data).hexdigest(), artifact_id)
    store.save_execution_spools(request, ProcessResult(0, 0, stdout_spool=meta))
    return path


def _finish(store, request, status: str = "succeeded") -> None:
    run = store.get_run(request.run_id)
    store.transition(run.id, run.status, "running")
    store.transition(run.id, "running", status)


def _archive_conversation(client, conversation_id: str) -> None:
    response = client.post(f"/api/workbench/conversations/{conversation_id}/archive")
    assert response.status_code == 200, response.text


def test_conversation_delete_removes_published_and_orphan_spool_only(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    request = make_request(store)
    published = _publish(store, request, "a" * 32, b"published")
    orphan = _spool_path(request, "b" * 32, b"orphan")
    ordinary = Path(store.get_workspace(conversation.workspace_id).root_path) / "keep.txt"
    ordinary.write_bytes(b"keep")
    _finish(store, request, status="failed")
    _archive_conversation(client, conversation.id)

    response = client.delete(f"/api/workbench/conversations/{conversation.id}")

    assert response.status_code == 204, response.text
    assert not published.exists() and not orphan.exists()
    ExecutionSpool(request.scope.runtime_home / "execution_spool", request.attempt_id).delete_attempt()
    assert ordinary.read_bytes() == b"keep"
    with store.sessions() as session:
        assert session.get(ArtifactRecord, "a" * 32) is None
    assert client.get(f"/api/workbench/conversations/{conversation.id}/snapshot").status_code == 404


def test_conversation_delete_does_not_remove_another_conversation_spool(client):
    store = client.app.state.store
    workspace_id = store.list_conversations()[0].workspace_id
    first = store.create_conversation(workspace_id, "first")
    second = store.create_conversation(workspace_id, "second")
    first_request = make_request(store, first.id)
    second_request = make_request(store, second.id)
    first_path = _publish(store, first_request, "c" * 32, b"first")
    second_path = _publish(store, second_request, "d" * 32, b"second")
    _finish(store, first_request)
    _finish(store, second_request)
    _archive_conversation(client, first.id)

    assert client.delete(f"/api/workbench/conversations/{first.id}").status_code == 204
    assert not first_path.exists()
    assert second_path.read_bytes() == b"second"


def test_conversation_spool_delete_failure_keeps_db_and_retry_succeeds(client, monkeypatch):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    request = make_request(store)
    path = _publish(store, request, "e" * 32, b"blocked")
    _finish(store, request)
    _archive_conversation(client, conversation.id)
    original = ExecutionSpool.delete_attempt

    def fail(self):
        raise OSError("filesystem unavailable")

    monkeypatch.setattr(ExecutionSpool, "delete_attempt", fail)
    denied = client.delete(f"/api/workbench/conversations/{conversation.id}")
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "artifact_spool_delete_failed"
    assert str(path) not in denied.text
    assert path.exists()
    assert client.get(f"/api/workbench/conversations/{conversation.id}/snapshot").status_code == 200

    monkeypatch.setattr(ExecutionSpool, "delete_attempt", original)
    assert client.delete(f"/api/workbench/conversations/{conversation.id}").status_code == 204
    assert not path.exists()


def test_conversation_spool_cleanup_survives_restart(settings):
    with authorized_client(create_test_app(settings)) as first:
        store = first.app.state.store
        conversation = store.list_conversations()[0]
        request = make_request(store)
        path = _publish(store, request, "f" * 32, b"restart")
        _finish(store, request)
        _archive_conversation(first, conversation.id)

    with authorized_client(create_test_app(settings)) as second:
        response = second.delete(f"/api/workbench/conversations/{conversation.id}")

    assert response.status_code == 204, response.text
    assert not path.exists()


def test_workspace_delete_removes_only_its_spool_and_retains_user_file(client, tmp_path):
    store = client.app.state.store
    initial = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
    workspace = client.post(
        "/api/workbench/workspaces",
        json={"name": "待删除", "root_path": str(tmp_path / "delete-me")},
    ).json()
    other_workspace = client.post(
        "/api/workbench/workspaces",
        json={"name": "保留", "root_path": str(tmp_path / "keep-me")},
    ).json()
    client.post(f"/api/workbench/workspaces/{initial}/activate")
    conversation = client.post(
        "/api/workbench/conversations",
        json={"title": "delete", "workspace_id": workspace["id"]},
    ).json()
    other_conversation = client.post(
        "/api/workbench/conversations",
        json={"title": "keep", "workspace_id": other_workspace["id"]},
    ).json()
    deleted_request = make_request(store, conversation["id"])
    kept_request = make_request(store, other_conversation["id"])
    deleted_path = _publish(store, deleted_request, "1" * 32, b"delete")
    kept_path = _publish(store, kept_request, "2" * 32, b"keep")
    _finish(store, deleted_request)
    _finish(store, kept_request)
    ordinary = Path(workspace["root_path"]) / "user.txt"
    ordinary.write_bytes(b"user")
    assert client.post(f"/api/workbench/workspaces/{workspace['id']}/archive").status_code == 200

    response = client.delete(f"/api/workbench/workspaces/{workspace['id']}")

    assert response.status_code == 204, response.text
    assert not deleted_path.exists()
    assert kept_path.read_bytes() == b"keep"
    assert ordinary.read_bytes() == b"user"
    with store.sessions() as session:
        assert session.get(ArtifactRecord, "1" * 32) is None
        assert session.get(ArtifactRecord, "2" * 32) is not None
