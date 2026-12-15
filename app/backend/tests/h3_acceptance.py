"""Issue #15 阶段 A。默认离线。每个样本独占临时 Git、Store 和 Run。"""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

from h3_provider import MODEL, OPERATORS, PROTOCOL, Rejected, choose, from_environment

from application.artifacts.ports import ArtifactRead
from application.runs.journal import EventJournal
from composition.adapters import ArtifactAdapter, RunTraceAdapter
from composition.change_set import HostChangeSetManager
from composition.host_shell import HostShellExecutor
from domain.policy import ALLOWED_TOOL_NAMES, DISABLED_TOOL_NAMES
from domain.shell import ShellToolRequest
from execution.bwrap import BwrapExecutionBackend
from execution.toolchain import ToolchainDeclaration, ToolchainDoctor, ToolRequirement
from store import WorkbenchStore


@dataclass(frozen=True)
class Task:
    description: str
    expression: str
    cases: tuple[tuple[int, int, int], ...]
    initial: tuple[str, int]
    repair: tuple[str, int]


TASKS = {
    "inclusive": Task(
        "Count integers in [x, y], x <= y.",
        "(y {op} x) + {offset}",
        ((3, 3, 1), (2, 5, 4), (-3, 0, 4)),
        ("subtract", 0),
        ("subtract", 1),
    ),
    "pages": Task(
        "Count pages for x items, y=10 items per page. Empty input takes zero pages.",
        "(x + {offset}) {op} y",
        ((11, 10, 2), (10, 10, 1), (0, 10, 0), (1, 10, 1), (21, 10, 3)),
        ("floor_divide", 0),
        ("floor_divide", 9),
    ),
}
TEST = "python -B check.py"
CHECK = """from solution import solve

for x, y, expected in {cases}:
    actual = solve(x, y)
    if actual != expected:
        print("FAIL x=%d y=%d expected=%d actual=%d" % (x, y, expected, actual))
        raise SystemExit(1)
print("PASS")
"""


def setup_repo(root, task):
    root.mkdir(exist_ok=True)
    (root / "solution.py").write_text("def solve(x, y):\n    raise NotImplementedError\n")
    (root / "check.py").write_text(CHECK.format(cases=task.cases))
    for args in (("init", "-q", "--template="), ("add", "solution.py", "check.py"), ("commit", "-qm", "base")):
        subprocess.run(
            ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", *args],
            cwd=root,
            check=True,
            capture_output=True,
            timeout=10,
            env={"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull},
        )


def grant_for(root):
    lock = Path(__file__).resolve().parents[3] / "mise.toml"
    minor = tomllib.loads(lock.read_text())["tools"]["python"]
    version = platform.python_version()
    if not version.startswith(minor + "."):
        raise Rejected("python_version_mismatch")
    python = Path(sys.executable).resolve(strict=True)
    if (python.parent / "python").resolve() != python:
        raise Rejected("python_executable_mismatch")
    tool = ToolRequirement("python", python, python.parent.parent, version)
    return ToolchainDoctor().doctor(ToolchainDeclaration("h3-s8", (tool,)), workspace_roots=(root,))


async def execute(host, report, command):
    context = host.context_for_run(report["run_id"], f"step-{len(report['commands']) + 1}")
    request = ShellToolRequest.from_model_arguments(
        {"command": command, "description": "H3 isolated fixture", "workdir": ".", "timeout_ms": 10000},
        context,
    )
    result = await host.execute_for_agent(request, context)
    step = {"command": command, "exit_code": result.get("exit_code"), "tool_call_id": context.tool_call_id}
    report["commands"].append(step)
    if result.get("error") or any(
        result.get(k) for k in ("unknown_side_effects", "timed_out", "cancelled", "output_limit_reached")
    ):
        raise Rejected("execution_failed")
    if command == TEST:
        preview = result.get("stdout_preview", "").strip()
        if not re.fullmatch(r"PASS|FAIL x=-?\d+ y=-?\d+ expected=-?\d+ actual=-?\d+", preview) or len(preview) > 120:
            raise Rejected("invalid_test_output")
        step["preview"] = preview
    elif step["exit_code"] != 0:
        raise Rejected("edit_failed")
    return step


async def exercise(host, report, task, request):
    prompt = f"{task.description} Implement solve(x,y) with template {task.expression}. "
    feedback = "First reproduce the naive implementation with zero offset, then wait for test feedback."
    for turn, scripted in enumerate((task.initial, task.repair)):
        if request:
            http = {}
            report["http"].append(http)
            op, offset = await asyncio.to_thread(choose, prompt + feedback, http, request)
        else:
            op, offset = scripted
        # 仅从本地运算符表和有界整数生成表达式。外部文本不进入命令。
        expr = task.expression.format(op=OPERATORS[op], offset=offset)
        await execute(host, report, f"printf '%s\\n' 'def solve(x, y):' '    return {expr}' > solution.py")
        step = await execute(host, report, TEST)
        if turn == 0:
            if step["exit_code"] != 1 or not step["preview"].startswith("FAIL "):
                raise Rejected("expected_failure_missing")
            feedback = f"Previous expression: {expr}. Test: {step['preview']}. Repair the implementation."
            report["verified"].append("first_test_failed")
        elif step["exit_code"] != 0 or step["preview"] != "PASS":
            raise Rejected("repair_failed")
        else:
            report["verified"].append("second_test_passed")


def collect(store, conversation_id, report):
    trace = RunTraceAdapter(store).trace(report["run_id"])
    if not trace.report and report["commands"]:
        raise Rejected("missing_trace_report")
    if trace.report:
        report["trace_status"] = trace.report["status"]
        report["unverified"].extend(trace.report["limitations"])
    if [(c["command_display"], c["exit_code"]) for c in trace.commands] != [
        (c["command"], c["exit_code"]) for c in report["commands"]
    ]:
        raise Rejected("trace_mismatch")
    for actual, step in zip(trace.commands, report["commands"], strict=True):
        if actual["tool_call_id"] != step["tool_call_id"] or actual["attempt_id"] != report["attempt_id"]:
            raise Rejected("trace_identity_mismatch")
        step["execution_id"] = actual["execution_id"]
    if not trace.change_sets:
        raise Rejected("missing_change_set")
    (change,) = trace.change_sets
    (artifact,) = store.change_set_artifacts_for_run(trace.run_id)
    patch = ArtifactAdapter(store).resolve(change["artifact_id"], ArtifactRead(conversation_id)).content
    if hashlib.sha256(patch).hexdigest() != change["patch_sha256"]:
        raise Rejected("invalid_patch_hash")
    metadata = artifact.change_set_metadata
    report["change_set"] = {
        key: metadata[key]
        for key in (
            "change_set_id",
            "baseline_digest",
            "baseline_kind",
            "patch_sha256",
            "complete",
            "limitations",
            "summary",
        )
    }
    report["change_set"]["artifact_id"] = change["artifact_id"]
    report["modified_files"] = [item["path"] for item in change["files"]]
    report["patch"] = patch.decode()
    if (
        report["modified_files"] != ["solution.py"]
        or b"+    return " not in patch
        or b"-    raise NotImplementedError" not in patch
        or metadata["baseline_kind"] != "git_tree"
        or change["history_limitations"]
        or set(change["limitations"]) - {"ignored_shell_writes"}
    ):
        raise Rejected("invalid_change_set")
    report["verified"].append("trace_and_patch")


async def run_case(directory, report, task, request):
    if (
        "shell" not in ALLOWED_TOOL_NAMES
        or {"bash", "execute"}.intersection(ALLOWED_TOOL_NAMES)
        or not {"bash", "execute"}.issubset(DISABLED_TOOL_NAMES)
    ):
        raise Rejected("production_policy_changed")
    root = directory / "workspace"
    grant = grant_for(root)
    report["toolchain"] = {"python": grant.executables[0].version, "manifest_hash": grant.manifest_hash}
    store = WorkbenchStore(f"sqlite:///{directory / 'workbench.db'}")
    manager = HostChangeSetManager(store)
    try:
        store.create_all()
        store.ensure_default(MODEL, root)
        conversation = store.list_conversations()[0]
        run, _ = store.create_run(conversation.id, "h3-s8-fixture-operation", task.description, toolchain=grant)
        host = HostShellExecutor(
            store,
            lambda frozen: BwrapExecutionBackend(toolchain=frozen, require_toolchain=True),
            EventJournal(store, snapshot_provider=store.snapshot),
            change_sets=manager,
        )
        context = host.context_for_run(run.id, "step-1")
        if context.scope.working_root != root:
            raise Rejected("unexpected_workspace")
        report.update(run_id=run.id, attempt_id=context.attempt_id)
        await asyncio.to_thread(setup_repo, root, task)
        run = store.transition(run.id, "pending", "running")
        try:
            await exercise(host, report, task, request)
        except Rejected as exc:
            report["error"] = str(exc)
        status = "failed" if report["error"] else "succeeded"
        await manager.finalize_run(run, context.attempt_id, status)
        store.transition(run.id, "running", status)
        collect(store, conversation.id, report)
    finally:
        await manager.close()
        store.engine.dispose()


async def sample(name, request=None):
    report = {
        "task": name,
        "mode": "provider" if request else "fixture",
        "model": MODEL if request else None,
        "protocol": PROTOCOL if request else None,
        "http": [],
        "commands": [],
        "modified_files": [],
        "verified": [],
        "unverified": ["production_agent", "security_matrix"],
        "error": None,
    }
    if not request:
        report["unverified"].append("real_model")
    try:
        with tempfile.TemporaryDirectory(prefix="h3-s8-") as tmp:
            await run_case(Path(tmp), report, TASKS[name], request)
    except Rejected as exc:
        report["error"] = report["error"] or str(exc)
    except Exception as exc:
        report["error"] = report["error"] or type(exc).__name__
    for check in ("first_test_failed", "second_test_passed", "trace_and_patch"):
        if check not in report["verified"]:
            report["unverified"].append(check)
    report["success"] = report["error"] is None
    return report


async def batch(names, samples, request=None):
    totals = {}
    for name in names:
        successes = 0
        for index in range(1, samples + 1):
            report = await sample(name, request)
            successes += int(report["success"])
            yield {"sample": index, **report}
        totals[name] = {"successes": successes, "failures": samples - successes, "success_rate": successes / samples}
    yield {
        "tasks": totals,
        "mode": "provider" if request else "fixture",
        "production_shell": "requires_toolchain_grant",
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=list(TASKS))
    parser.add_argument("--samples", type=int, default=1, help="每任务独立样本数")
    parser.add_argument("--real", action="store_true", help="向真实 Provider 请求结构化参数")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples 必须为正数")
    request = from_environment() if args.real else None
    failed = False
    async for row in batch([args.task] if args.task else TASKS, args.samples, request):
        print(json.dumps(row, ensure_ascii=False), flush=True)
        failed |= row.get("success") is False
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
