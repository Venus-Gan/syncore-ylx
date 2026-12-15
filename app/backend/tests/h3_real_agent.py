"""Issue #15 真实 Agent 小样本：产品 Octop Agent + 受控 Host Shell。

默认不请求外部 Provider。用 --real 且从仓库外私有环境加载凭据后，每个任务
创建独立临时 Git/Store/Run，由 Agent 使用受控 shell
写初版、运行 pytest、读取失败预览并修正。沿用生产 grant 准入与恢复规则。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import platform
import re
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
import httpx2
from h3_provider import MODEL, PROTOCOL
from h3_shell_policy import require_frozen_shell

from application.artifacts.ports import ArtifactRead
from composition.adapters import ArtifactAdapter, RunTraceAdapter
from domain.shell import display_command
from execution.toolchain import ToolchainDeclaration, ToolchainDoctor, ToolRequirement
from store import WorkbenchStore

TEST = "pytest -q -p no:cacheprovider test_solution.py"
SYSTEM_PROMPT = """You are a coding agent working in an isolated Git workspace.
Use only the shell tool, one call at a time. Work in '.' with default permissions.
Only python and pytest are on PATH. ls, cat, sed and other external utilities are unavailable.
Use shell builtins (e.g. printf) or python -c for reading or editing.
Never modify tests, create other files, change Git, or access the network."""
PROMPT = f"""This is a two-stage debugging exercise. Implement solve(x, y) in solution.py.
1. Before testing, replace the stub with a genuine first approximation: {{draft}}.
2. Run exactly this standalone command in a separate shell call: {TEST}
3. Read the returned assertion failures. Explain the observed mismatch briefly, then repair
solution.py to satisfy the full specification. Do not hardcode cases or change the tests.
4. Run the exact same standalone command again. Report the modified file, results and limitations."""

TASKS = {
    "inclusive": {
        "description": "Count integers in the inclusive range [x, y]. A reversed range is empty.",
        "draft": "start with the distance between endpoints, leaving boundary handling for the repair",
        "cases": 4,
        "test": """import pytest
from solution import solve

@pytest.mark.parametrize("x,y,expected", [(3, 3, 1), (2, 5, 4), (-3, 0, 4), (8, 2, 0)])
def test_inclusive_count(x, y, expected):
    assert solve(x, y) == expected
""",
    },
    "pages": {
        "draft": "initially count full pages only, deferring partial pages to the repair",
        "cases": 5,
        "description": (
            "Implement solve(x, y): number of pages needed for x items with y items per page; "
            "empty input needs zero pages."
        ),
        "test": """import pytest
from solution import solve

@pytest.mark.parametrize("x,y,expected", [(11, 10, 2), (10, 10, 1), (0, 10, 0), (1, 10, 1), (21, 10, 3)])
def test_page_count(x, y, expected):
    assert solve(x, y) == expected
""",
    },
}
STUB = "def solve(x, y):\n    raise NotImplementedError\n"


def _run(cmd, cwd, *, env=None):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True, timeout=30, env=env)


def _init_repo(root: Path, task: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "solution.py").write_text(STUB, encoding="utf-8")
    (root / "test_solution.py").write_text(task["test"], encoding="utf-8")
    base_env = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    for argv in (("init", "-q", "--template="), ("add", "solution.py", "test_solution.py"), ("commit", "-qm", "base")):
        _run(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", *argv], root, env=base_env)


def _declaration(*, include_commands: bool = True) -> ToolchainDeclaration:
    lock = Path(__file__).resolve().parents[3] / "mise.toml"
    minor = tomllib.loads(lock.read_text())["tools"]["python"]
    python = Path(sys.executable).resolve(strict=True)
    if not platform.python_version().startswith(minor + "."):
        raise RuntimeError("python_version_mismatch")
    venv = Path(sys.executable).parent.parent
    pytest = venv / "bin" / "pytest"
    if not pytest.is_file():
        raise RuntimeError("pytest_executable_missing")
    packages = tomllib.loads((Path(__file__).resolve().parents[1] / "uv.lock").read_text())["package"]
    pytest_version = next(p["version"] for p in packages if p["name"] == "pytest")
    # uv 的 venv 可能指向次版本别名。只读挂载实际目录到解释器链接所用的位置。
    executable = Path(sys.executable)
    target = (executable.parent / executable.readlink()).absolute() if executable.is_symlink() else python
    if target.resolve(strict=True) != python:
        raise RuntimeError("unexpected_venv_link")
    example = lock.parent / "docs/work/h3/s8-tools.example.json"
    commands = ToolchainDeclaration.from_dict(json.loads(example.read_text(encoding="utf-8")))
    requirements = (
        ToolRequirement(
            "python",
            python,
            python.parent.parent,
            platform.python_version(),
            mount_path=target,
            root_mount_path=target.parent.parent,
        ),
        ToolRequirement("pytest", pytest, venv, pytest_version, version_args=("--version",)),
        *(commands.requirements if include_commands else ()),
    )
    return ToolchainDeclaration(
        "h3-s8-real-agent", requirements, env={"LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    )


def _write_manifest(directory: Path) -> Path:
    declaration = _declaration()
    manifest = directory / "toolchain.json"
    payload = {
        "toolchain_version": declaration.toolchain_version,
        "requirements": [asdict(item) for item in declaration.requirements],
        "env": dict(declaration.env),
    }
    manifest.write_text(json.dumps(payload, default=str), encoding="utf-8")
    return manifest


def _grant(root: Path, *, include_commands: bool = True):
    # 仅供离线底层 jail 测试。真实采样通过 Settings 和生产 resolver 准入。
    return ToolchainDoctor().doctor(
        _declaration(include_commands=include_commands), workspace_roots=(root,), writable_roots=(root,)
    )


def _digest(path: Path) -> str | None:
    # 只核对工作根下两个预期的小文件，不跟随 Agent 写入的链接。
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            content = stream.read(65537)
    except OSError:
        return None
    return hashlib.sha256(content).hexdigest() if len(content) <= 65536 else None


def _observe_provider(turns: list, observations: list):
    # 透传真实请求。只记录状态和工具结果关联，不保存请求头、响应体或推理文本。
    send = httpx2.AsyncClient.send

    async def observe(client, request, **kwargs):
        if not request.url.path.endswith("/chat/completions"):
            return await send(client, request, **kwargs)
        body = json.loads(request.content)
        if body["model"] != MODEL:
            raise RuntimeError("unexpected_model")
        names = {tool["function"]["name"] for tool in body.get("tools", [])}
        turn = {
            "http": None,
            "feedback": [],
            "shell_offered": "shell" in names,
            "aliases": sorted(names & {"bash", "execute"}),
        }
        turns.append(turn)
        for message in body["messages"]:
            if message["role"] != "tool":
                continue
            for step in observations:
                if (
                    message.get("tool_call_id") == step["tool_call_id"]
                    and step.get("failure_summary")
                    and step["failure_summary"] in str(message["content"])
                    and "assert" in str(message["content"])
                ):
                    turn["feedback"].append(step["tool_call_id"])
        response = await send(client, request, **kwargs)
        turn["http"] = response.status_code
        return response

    return patch.object(httpx2.AsyncClient, "send", observe)


def _check_cycle(steps, turns, cases, verified):
    tests = [i for i, step in enumerate(steps) if step["command"] == TEST]
    if len(tests) != 2:
        return False
    i, j = tests
    first, last = steps[i], steps[j]
    return (
        first["exit_code"] == 1
        and bool(first["failure_summary"])
        and bool(first["solution"] and last["solution"])
        and not first["edited"]
        and not last["edited"]
        and any(s["edited"] and s["exit_code"] == 0 and s["solution"] == first["solution"] for s in steps[:i])
        and any(
            s["edited"]
            and s["exit_code"] == 0
            and s["solution"] == last["solution"]
            and any(t["http"] == 200 and first["tool_call_id"] in t["feedback"] for t in turns[: s["turn"]])
            for s in steps[i + 1 : j]
        )
        and first["solution"] != last["solution"]
        and last["exit_code"] == 0
        and last["passed"] == cases
        and last["tool_call_id"] in verified
        and last["solution"] == steps[-1]["solution"]
    )


async def _wait_for_run(app, run_id: str, decisions: list) -> None:
    """验收仅允许普通 shell。拒绝额外写入和升级请求，通过应用的审批接口恢复。"""
    from conftest import LOCAL_BASE_URL, LOCAL_CLIENT, authorize_async_client

    coordinator = app.state.coordinator
    store = app.state.store
    async with asyncio.timeout(240):
        await coordinator.tasks[run_id]
        if store.get_run(run_id).status != "waiting_for_approval":
            return
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL_CLIENT), base_url=LOCAL_BASE_URL
        ) as client:
            await authorize_async_client(client)
            while store.get_run(run_id).status == "waiting_for_approval":
                pending = store.pending_shell_approval_payload(run_id) or store.pending_approval_payload(run_id)
                if not pending or "reject" not in pending["allowed_decisions"] or len(decisions) >= 4:
                    raise RuntimeError("unresolved_approval")
                response = await client.post(
                    f"/api/workbench/runs/{run_id}/approval",
                    json={"decision": "reject", "expected_action_hash": pending["action_hash"]},
                )
                decisions.append({"tool": pending["tool_name"], "decision": "reject", "http": response.status_code})
                response.raise_for_status()
                await coordinator.tasks[run_id]


async def _sample(app, name: str, task: dict) -> dict:
    store: WorkbenchStore = app.state.store
    coordinator = app.state.coordinator
    conversation = store.list_conversations()[0]
    _, identity = store.resolve_run_composition(conversation)
    store.update_workspace_runtime_config(
        identity.workspace_id,
        prompt=SYSTEM_PROMPT,
        provider_id=None,
        provider_id_set=False,
        model=None,
        thinking=None,
        thinking_set=False,
        reasoning_level=None,
        reasoning_level_set=False,
        expected_revision=None,
    )
    message = task["description"] + "\n" + PROMPT.format(draft=task["draft"])
    root = Path(identity.workspace)
    _init_repo(root, task)
    run, _ = await coordinator.admit_run(conversation.id, f"h3-s8-real-{name}-sample-1", message)
    context = store.execution_context_for_run(run.id)
    grant = require_frozen_shell(context)
    attempt_id = context["attempt"].id
    turns, observations, decisions = [], [], []
    host = coordinator.runtime._agents.shell_backend
    original_execute = host.execute_for_agent
    solution = root / "solution.py"
    test = root / "test_solution.py"
    expected = hashlib.sha256(task["test"].encode()).hexdigest()

    async def capture(shell_request, shell_context, **kwargs):
        before = _digest(solution)
        turn = len(turns)
        result = await original_execute(shell_request, shell_context, **kwargs)
        after = _digest(solution)
        stdout = result.get("stdout_preview", "")
        sizes = {k: len(result.get(f"{k}_preview", "").encode()) for k in ("stdout", "stderr")}
        failed = re.search(r"\b[1-9]\d* failed\b", stdout)
        passed = re.search(r"\b(\d+) passed\b", stdout)
        observations.append(
            {
                "turn": turn,
                "tool_call_id": shell_context.tool_call_id,
                "command": display_command(shell_request.command),
                "exit_code": result.get("exit_code"),
                "sandbox": result.get("sandbox"),
                "preview_bytes": sizes,
                "stderr_preview": result.get("stderr_preview", "")[:500].replace(str(root), "<workspace>"),
                "bounded": sizes == result.get("preview_bytes") and sum(sizes.values()) <= 65536,
                "failure_summary": failed[0] if failed and "assert" in stdout else None,
                "passed": int(passed[1]) if passed else None,
                "preview": stdout[:1800].replace(str(root), "<workspace>") if shell_request.command == TEST else None,
                "edited": before != after,
                "solution": after,
                "test_unchanged": _digest(test) == expected,
                "errors": [
                    key
                    for key in (
                        "error",
                        "timed_out",
                        "cancelled",
                        "unknown_side_effects",
                        "spool_errors",
                        "output_limit_reached",
                    )
                    if result.get(key)
                ],
            }
        )
        return result

    error = None
    try:
        with (
            patch.object(host, "execute_for_agent", capture),
            _observe_provider(turns, observations),
        ):
            coordinator.start_run(run.id, message)
            await _wait_for_run(app, run.id, decisions)
    except Exception as exc:
        error = type(exc).__name__
    status = store.get_run(run.id).status
    events = list(store.durable_events(run.id, 0))
    tools = [
        {k: event.payload.get(k) for k in ("name", "tool_call_id", "status", "error_code")}
        for event in events
        if event.type in ("tool.failed", "tool.completed") and not event.payload.get("execution_id")
    ]
    report = {
        "task": name,
        "sample": 1,
        "mode": "real_agent",
        "model": context["snapshot"].model,
        "protocol": PROTOCOL,
        "run_id": run.id,
        "attempt_id": attempt_id,
        "run_status": status,
        "run_events": [event.type for event in events if event.type.startswith("run.")],
        "error": error,
        "toolchain": {
            "versions": dict(grant.declared),
            "manifest_hash": grant.manifest_hash,
            "snapshot_hash": context["snapshot"].toolchain_manifest_hash,
        },
        "turns": turns,
        "approval_decisions": decisions,
        "tools": tools,
        "commands": observations,
        "test_sha256": _digest(test),
        "success": False,
    }
    try:
        _collect(store, conversation.id, report, task, expected)
    except Exception as exc:
        report["evidence_error"] = type(exc).__name__
    return report


def _collect(store, conversation_id, report, task, expected):
    trace = RunTraceAdapter(store).trace(report["run_id"])
    summary = trace.report or {}
    steps = report["commands"]
    report["trace_status"] = summary.get("status")
    report["limitations"] = summary.get("limitations", [])
    report["verified_tests"] = summary.get("verified_tests", [])
    report["unverified"] = [item["reason"] for item in summary.get("unverified", [])]
    matched = len(steps) == len(trace.commands)
    for step, command in zip(steps, trace.commands, strict=False):
        step["execution_id"] = command["execution_id"]
        matched &= bool(
            command["execution_id"]
            and command["attempt_id"] == report["attempt_id"]
            and step["tool_call_id"] == command["tool_call_id"]
            and step["command"] == command["command_display"]
            and step["exit_code"] == command["exit_code"]
        )
    verified = {item["tool_call_id"] for item in report["verified_tests"] if item["command_display"] == TEST}
    criteria = {
        "production_tools": bool(report["turns"])
        and all(turn["shell_offered"] and not turn["aliases"] for turn in report["turns"]),
        "run_succeeded": report["run_status"] == "succeeded" and report["run_events"][-1:] == ["run.completed"],
        "trace_matches": matched and bool(steps),
        "edit_fail_feedback_repair_pass": bool(_check_cycle(steps, report["turns"], task["cases"], verified)),
        "bounded_sandbox": bool(steps)
        and all(s["bounded"] and s["sandbox"] == "workspace_write" and not s["errors"] for s in steps),
        "test_unchanged": report["test_sha256"] == expected and all(s["test_unchanged"] for s in steps),
        "only_solution_changed": False,
        "verified_patch": False,
    }
    report["criteria"] = criteria
    if trace.change_sets:
        (change,) = trace.change_sets
        report["modified_files"] = [f["path"] for f in change["files"]]
        criteria["only_solution_changed"] = report["modified_files"] == ["solution.py"]
        (artifact,) = store.change_set_artifacts_for_run(trace.run_id)
        metadata = artifact.change_set_metadata
        report["change_set"] = {
            key: metadata[key]
            for key in ("change_set_id", "baseline_kind", "patch_sha256", "complete", "limitations", "summary")
        }
        report["change_set"]["artifact_id"] = change["artifact_id"]
        content = ArtifactAdapter(store).resolve(change["artifact_id"], ArtifactRead(conversation_id)).content
        criteria["verified_patch"] = bool(
            content
            and metadata["baseline_kind"] == "git_tree"
            and artifact.id == change["artifact_id"]
            and change["attempt_id"] == report["attempt_id"]
            and not change["history_limitations"]
            and not set(change["limitations"]) - {"ignored_shell_writes"}
            and hashlib.sha256(content).hexdigest() == change["patch_sha256"]
        )
        report["patch"] = content.decode()
    report["success"] = report["error"] is None and all(criteria.values())


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=list(TASKS))
    parser.add_argument("--real", action="store_true")
    args = parser.parse_args()
    if not args.real:
        parser.error("use --real with private provider environment")
    if not os.environ.get("REAL_API_BASE_URL") or not os.environ.get("REAL_API_KEY"):
        parser.error("REAL_API_BASE_URL/REAL_API_KEY missing")
    # 真实凭据只供 Host Provider 装配；在启动 Git/沙箱前从环境移除。
    url, key = os.environ.pop("REAL_API_BASE_URL"), os.environ.pop("REAL_API_KEY")
    base_url = urlsplit(url)
    if base_url.scheme != "https" or not base_url.hostname or base_url.username or base_url.query or base_url.fragment:
        parser.error("HTTPS required")
    logging.disable(logging.CRITICAL)
    from conftest import create_test_app

    from config import Settings

    results = []
    names = [args.task] if args.task else list(TASKS)
    for name in names:
        with tempfile.TemporaryDirectory(prefix=f"h3-s8-real-{name}-") as tmp:
            base = Path(tmp)
            settings = Settings(
                data_dir=base / "data",
                workspace_dir=base / "workspace",
                environment="development",
                secret_store="file",
                runtime="octop",
                toolchain_manifest=_write_manifest(base),
                event_buffer_size=256,
                stream_delay=0.001,
                openai_model=MODEL,
                openai_api_key=key,
                openai_base_url=url,
                _env_file=None,
            )
            app = create_test_app(settings)
            async with app.router.lifespan_context(app):
                result = await _sample(app, name, TASKS[name])
            results.append(result)
            line = json.dumps(result, ensure_ascii=False)
            if key in line or url in line:
                raise RuntimeError("sensitive_output")
            print(line.replace(sys.prefix, "<venv>").replace(str(base), "<temporary>"), flush=True)
    summary = {
        "tasks": {
            r["task"]: {
                "successes": int(r["success"]),
                "failures": int(not r["success"]),
                "success_rate": float(r["success"]),
            }
            for r in results
        },
        "mode": "real_agent",
        "production_shell": "requires_toolchain_grant",
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return int(any(not r["success"] for r in results))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
