"""真实回环 HTTP、Coordinator、Octop/LangGraph 和 bwrap 的 Shell 审批回归。"""

import asyncio
import json
import shutil
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from conftest import authorize_async_client, create_test_app
from langchain_core.tools import ToolException
from test_g2a_security_hitl import MockOpenAI
from test_h3_host_shell import _grant

from composition.host_shell import HostShellError
from config import Settings
from domain.policy import allowed_tools_for_run, security_snapshot
from domain.shell import ShellToolRequest
from runtime.octop.shell import build_shell_tool

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("bwrap") or not shutil.which("git"),
    reason="需要 Linux、bwrap 和 Git",
)


class ApprovalProvider(MockOpenAI):
    """仅确定审批动作。HTTP 决策、图中断与恢复、真实命令均走产品实现。"""

    def _stream_tool(self, writer, name, args):
        super()._stream_tool(
            writer,
            "shell",
            {
                "command": (
                    "git --version && ! command -v cat && ! command -v ls && printf approved >> .git/approval-marker"
                ),
                "description": "检查一次性授权",
                "sandbox_permissions": "git_write",
                "justification": "验证精确升级审批",
                "timeout_ms": 5000,
            },
        )


@asynccontextmanager
async def _http(app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, ws="none"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Host 未启动")
                    await asyncio.sleep(0.01)
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{sock.getsockname()[1]}", trust_env=False
            ) as client:
                await authorize_async_client(client)
                yield client
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_shell_http_claim_resume_and_single_consumption(tmp_path, monkeypatch, decision):
    grant = _grant(tmp_path)
    (git,) = grant.executables
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "toolchain_version": "h3-http",
                "requirements": [
                    {
                        "name": git.name,
                        "executable": str(git.host_realpath),
                        "root": str(grant.roots[0].host_realpath),
                        "declared_version": git.version,
                    }
                ],
            }
        )
    )
    provider = ApprovalProvider()
    try:
        settings = Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            workspace_dir=tmp_path / "workspace",
            secret_store="file",
            runtime="octop",
            toolchain_manifest=manifest,
            openai_model="mock-model",
            openai_api_key="test-key",
            openai_base_url=provider.base_url,
        )
        await asyncio.to_thread(
            subprocess.run, ["git", "init", "-q", "--template=", str(settings.workspace_dir)], check=True
        )
        app = create_test_app(settings)
        async with _http(app) as client:
            await _exercise(
                client, app, provider, settings.workspace_dir / ".git" / "approval-marker", monkeypatch, decision
            )
    finally:
        await asyncio.to_thread(provider.close)


async def _exercise(client, app, provider, marker, monkeypatch, decision):
    coordinator = app.state.coordinator
    store = app.state.store
    conversation = store.list_conversations()[0]
    path = f"/api/workbench/conversations/{conversation.id}"
    created = await client.post(f"{path}/runs", json={"message": "检查审批", "operation_id": f"h3-http-{decision}"})
    assert created.status_code == 202, created.text
    run_id = created.json()["run"]["id"]
    run_path = f"/api/workbench/runs/{run_id}"
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), 20)
    run = (await client.get(run_path)).json()
    assert run["status"] == "waiting_for_approval", run
    pending = (await client.get(f"{path}/snapshot")).json()["approval"]
    assert pending["tool_name"] == "shell"
    assert pending["parameters"]["sandbox_permissions"] == "git_write"
    action_hash = pending["action_hash"]
    assert len(action_hash) == 64
    assert not marker.exists()
    assert len(provider.requests) == 1
    assert [t["function"]["name"] for t in provider.requests[0]["tools"]].count("shell") == 1
    approval_path = f"{run_path}/approval"
    missing = await client.post(approval_path, json={"decision": decision})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "shell_approval_hash_required"
    wrong = await client.post(approval_path, json={"decision": decision, "expected_action_hash": "0" * 64})
    assert wrong.status_code == 409, wrong.text
    assert wrong.json()["error"]["code"] == "shell_approval_hash_mismatch"
    assert store.shell_approval(run_id, "call-mock")["status"] == "pending"
    assert not marker.exists()
    [accepted] = store.side_effects_for_run(run_id)
    assert accepted["status"] == "accepted"
    assert not any(e.type == "tool.started" for e in store.durable_events(run_id, 0))
    assert accepted["action_hash"] == action_hash
    assert accepted["invocation_id"] is not None
    [invocation] = store.invocations_for_run(run_id)
    assert invocation.id == accepted["invocation_id"]
    assert invocation.attempt_id == accepted["attempt_id"]
    assert invocation.invocation_thread_id == conversation.id
    states = []
    from execution.bwrap import BwrapExecutionBackend

    start = BwrapExecutionBackend.start

    async def observe(backend, execution):
        states.append(store.shell_approval(run_id, execution.tool_call_id)["status"])
        [effect] = store.side_effects_for_run(run_id)
        assert effect["id"] == accepted["id"] and effect["status"] == "started"
        return await start(backend, execution)

    monkeypatch.setattr(BwrapExecutionBackend, "start", observe)
    body = {"decision": decision, "expected_action_hash": action_hash}
    response = await client.post(approval_path, json=body)
    assert response.status_code == 200, response.text
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), 20)
    run = (await client.get(run_path)).json()
    # RunLoop 将拒绝后的 tool.failed 结算为失败，与既有文件工具审批一致。
    assert run["status"] == ("succeeded" if decision == "approve" else "failed"), run
    assert (await client.get(f"{path}/snapshot")).json()["approval"] is None
    duplicate = await client.post(approval_path, json=body)
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "approval_not_pending"
    assert len(provider.requests) == 2
    result = provider.requests[-1]["messages"][-1]
    assert result["role"] == "tool" and result["tool_call_id"] == "call-mock"
    status = store.shell_approval(run_id, "call-mock")["status"]
    events = store.durable_events(run_id, 0)
    starts = [e for e in events if e.type == "execution.started"]
    assert sum(e.type == "tool.started" for e in events) == (1 if decision == "approve" else 0)
    assert [e.type for e in events if e.type in {"run.completed", "run.failed"}] == [
        "run.completed" if decision == "approve" else "run.failed"
    ]
    if decision == "approve":
        assert states == ["consumed"]
        [completed] = store.side_effects_for_run(run_id)
        assert completed["id"] == accepted["id"] and completed["status"] == "completed"
        assert store.invocations_for_run(run_id)[0].status == "succeeded"
        assert status == "consumed" and len(starts) == 1
        assert marker.read_text() == "approved"
        assert json.loads(result["content"])["exit_code"] == 0
    else:
        assert not states and status == "cancelled" and not starts
        assert not marker.exists()
        assert "shell_approval_unavailable" in result["content"]
        assert store.shell_approval(run_id, "call-mock")["error_code"] == "approval_rejected"
        assert not any(e.type == "tool.completed" for e in events)


async def test_no_grant_omits_shell_from_production_request(tmp_path):
    class TextProvider(MockOpenAI):
        def _stream_tool(self, writer, name, args):
            self._stream_text(writer, "done")

    provider = TextProvider()
    try:
        settings = Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            workspace_dir=tmp_path / "workspace",
            secret_store="file",
            runtime="octop",
            toolchain_manifest=None,
            openai_model="mock-model",
            openai_api_key="test-key",
            openai_base_url=provider.base_url,
        )
        app = create_test_app(settings)
        async with _http(app) as client:
            conversation = app.state.store.list_conversations()[0]
            created = await client.post(
                f"/api/workbench/conversations/{conversation.id}/runs",
                json={"message": "test", "operation_id": "no-grant-request"},
            )
            assert created.status_code == 202
            run_id = created.json()["run"]["id"]
            await asyncio.wait_for(asyncio.gather(*list(app.state.coordinator.tasks.values())), 20)
            assert app.state.store.get_run(run_id).status == "succeeded"
            assert app.state.store.execution_context_for_run(run_id)["toolchain"] is None
            names = {t["function"]["name"] for t in provider.requests[0]["tools"]}
            assert names and names.isdisjoint({"shell", "bash", "execute"})
    finally:
        await asyncio.to_thread(provider.close)


async def test_no_grant_rejects_direct_shell_before_spawn(tmp_path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        workspace_dir=tmp_path / "workspace",
        secret_store="file",
        runtime="octop",
        toolchain_manifest=None,
        openai_model="mock-model",
        openai_api_key="test-key",
        openai_base_url="http://127.0.0.1:1/v1",
    )
    app = create_test_app(settings)
    async with app.router.lifespan_context(app):
        coordinator = app.state.coordinator
        store = app.state.store
        conversation = store.list_conversations()[0]
        run, _ = await coordinator.admit_run(conversation.id, "no-grant-direct-call", "test")
        assert "shell" in security_snapshot()["allowed_tools"]
        assert "shell" not in allowed_tools_for_run(allow_shell=False)
        host = coordinator.runtime._agents.shell_backend
        arguments = {"command": "printf refused > marker", "description": "未授权检查"}
        with pytest.raises(ToolException, match="shell_not_allowed"):
            await build_shell_tool(host).coroutine(**arguments, runtime=SimpleNamespace(config={}))
        context = host.context_for_run(run.id, "no-grant-call")
        assert context.snapshot.toolchain is None
        request = ShellToolRequest.from_model_arguments(arguments, context)
        with pytest.raises(HostShellError) as exc:
            await host.execute(request, context)
        assert exc.value.code == "toolchain_unavailable"
        assert not (context.scope.working_root / "marker").exists()
        assert not any(e.type == "execution.started" for e in store.durable_events(run.id, 0))
