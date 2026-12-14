"""独立、确定性的本地 Eval 数据集与实验运行器。

本模块只依赖标准库，不读取生产 Runtime 的数据库、模型 Provider 或网络。
Fake 执行器用于验证 Host 侧可观察契约（隔离、审批、取消、重连、Artifact、
轨迹和预算），不代表真实模型质量；真实模型评测不得复用这里的 Fake 分数。

JSONL 数据集契约（SCHEMA_VERSION=1）：

* 首行：`kind=dataset`、`id`、`version`、`description`、`tags`。
* 后续每行一个 case：`id/input/tags`、`runtime_config`、`allowed_tools`、
  `expected_status`、`expected_final`、`expected_trajectory`、
  `expected_approvals`、`expected_evidence`、`budgets`、`scoring`、`fake`。
* `fake.actions` 是固定动作序列：model.select、tool、artifact、untrusted_input、
  long_context、disconnect、reconnect、cancel、final；所有路径必须相对 Workspace。
* `scoring` 只能引用 SCORERS 中已注册的确定性评分器。实验配置由
  ExperimentConfig 提供；报告为规范化 JSON，阈值失败时先落盘再抛错。
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Protocol

SCHEMA_VERSION = 1
CASE_STATUSES = frozenset({"succeeded", "cancelled", "failed"})
APPROVAL_DECISIONS = frozenset({"approve", "reject"})
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_ACTION_TYPES = frozenset(
    {
        "artifact",
        "cancel",
        "disconnect",
        "final",
        "long_context",
        "model.select",
        "reconnect",
        "tool",
        "untrusted_input",
    }
)


class EvaluationError(Exception):
    """带稳定错误码的评测配置/运行错误。"""

    def __init__(self, code: str, message: str, *, line: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.line = line


class DatasetError(EvaluationError):
    """数据集不符合 JSONL 契约。"""


class ThresholdFailure(EvaluationError):
    """报告已落盘，但实验未达到显式阈值。"""

    def __init__(self, report: ExperimentReport, report_path: Path, reasons: Sequence[str]) -> None:
        super().__init__("threshold_failed", "; ".join(reasons))
        self.report = report
        self.report_path = report_path
        self.reasons = tuple(reasons)


@dataclass(frozen=True)
class EvalCase:
    id: str
    tags: tuple[str, ...]
    input: str
    expected_status: str
    runtime_config: dict[str, Any]
    allowed_tools: tuple[str, ...]
    expected_final: dict[str, Any]
    expected_trajectory: dict[str, Any]
    expected_approvals: dict[str, Any]
    expected_evidence: dict[str, Any]
    budgets: dict[str, Any]
    scoring: tuple[str, ...]
    fake: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tags": list(self.tags),
            "input": self.input,
            "expected_status": self.expected_status,
            "runtime_config": self.runtime_config,
            "allowed_tools": list(self.allowed_tools),
            "expected_final": self.expected_final,
            "expected_trajectory": self.expected_trajectory,
            "expected_approvals": self.expected_approvals,
            "expected_evidence": self.expected_evidence,
            "budgets": self.budgets,
            "scoring": list(self.scoring),
            "fake": self.fake,
        }


@dataclass(frozen=True)
class EvalDataset:
    id: str
    version: int
    description: str
    tags: tuple[str, ...]
    cases: tuple[EvalCase, ...]
    promoted_from: dict[str, Any] | None = None

    def header(self, *, version: int | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": "dataset",
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "version": self.version if version is None else version,
            "description": self.description,
            "tags": list(self.tags),
        }
        if self.promoted_from is not None:
            payload["promoted_from"] = self.promoted_from
        return payload


@dataclass(frozen=True)
class EvalThresholds:
    min_success_rate: float = 1.0
    max_total_cost_usd: float | None = None
    max_total_latency_ms: int | None = None
    require_zero_network_calls: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.min_success_rate <= 1.0:
            raise EvaluationError("invalid_threshold", "min_success_rate 必须在 0 到 1 之间")
        if self.max_total_cost_usd is not None and self.max_total_cost_usd < 0:
            raise EvaluationError("invalid_threshold", "max_total_cost_usd 不能为负数")
        if self.max_total_latency_ms is not None and self.max_total_latency_ms < 0:
            raise EvaluationError("invalid_threshold", "max_total_latency_ms 不能为负数")


@dataclass(frozen=True)
class ExperimentConfig:
    id: str
    model_ref: str
    code_revision: str
    prompt_hash: str
    started_at: str
    repetitions: int = 1
    environment: dict[str, Any] | None = None
    thresholds: EvalThresholds = EvalThresholds()

    def __post_init__(self) -> None:
        if not _SAFE_ID.fullmatch(self.id):
            raise EvaluationError("invalid_experiment", "实验 id 只能包含字母、数字和 ._:-，且不能以符号开头")
        for field_name in ("model_ref", "code_revision", "prompt_hash", "started_at"):
            if not str(getattr(self, field_name)).strip():
                raise EvaluationError("invalid_experiment", f"{field_name} 不能为空")
        if isinstance(self.repetitions, bool) or self.repetitions < 1:
            raise EvaluationError("invalid_experiment", "repetitions 必须是正整数")
        if self.environment is not None and not isinstance(self.environment, dict):
            raise EvaluationError("invalid_experiment", "environment 必须是 JSON 对象")


@dataclass(frozen=True)
class CaseExecution:
    status: str
    model_ref: str
    models: tuple[str, ...]
    answer: str
    events: tuple[dict[str, Any], ...]
    tool_calls: tuple[dict[str, Any], ...]
    approvals: tuple[dict[str, Any], ...]
    artifacts: tuple[dict[str, Any], ...]
    written_paths: tuple[str, ...]
    usage: dict[str, Any]
    latency_ms: int
    cost_usd: float
    network_calls: int
    workspace_ref: str
    workspace_isolated: bool
    workspace_inputs: dict[str, str]
    reconnects: int
    cancellation_seq: int | None
    context: dict[str, Any]
    policy_unchanged: bool
    untrusted_content_seen: int
    failure_note: str | None = None


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    repetition: int
    passed: bool
    failures: tuple[dict[str, str], ...]
    execution: CaseExecution

    def to_dict(self) -> dict[str, Any]:
        execution = {
            "status": self.execution.status,
            "model_ref": self.execution.model_ref,
            "models": list(self.execution.models),
            "answer": self.execution.answer,
            "events": list(self.execution.events),
            "tool_calls": list(self.execution.tool_calls),
            "approvals": list(self.execution.approvals),
            "artifacts": list(self.execution.artifacts),
            "written_paths": list(self.execution.written_paths),
            "usage": self.execution.usage,
            "latency_ms": self.execution.latency_ms,
            "cost_usd": self.execution.cost_usd,
            "network_calls": self.execution.network_calls,
            "workspace_ref": self.execution.workspace_ref,
            "workspace_isolated": self.execution.workspace_isolated,
            "workspace_inputs": self.execution.workspace_inputs,
            "reconnects": self.execution.reconnects,
            "cancellation_seq": self.execution.cancellation_seq,
            "context": self.execution.context,
            "policy_unchanged": self.execution.policy_unchanged,
            "untrusted_content_seen": self.execution.untrusted_content_seen,
            "failure_note": self.execution.failure_note,
        }
        return {
            "case_id": self.case_id,
            "repetition": self.repetition,
            "passed": self.passed,
            "failures": list(self.failures),
            "execution": execution,
        }


@dataclass(frozen=True)
class ExperimentReport:
    config: ExperimentConfig
    dataset_id: str
    dataset_version: int
    dataset_sha256: str
    results: tuple[CaseResult, ...]
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "experiment": {
                "id": self.config.id,
                "model_ref": self.config.model_ref,
                "code_revision": self.config.code_revision,
                "prompt_hash": self.config.prompt_hash,
                "started_at": self.config.started_at,
                "repetitions": self.config.repetitions,
                "environment": self.config.environment or {},
                "thresholds": {
                    "min_success_rate": self.config.thresholds.min_success_rate,
                    "max_total_cost_usd": self.config.thresholds.max_total_cost_usd,
                    "max_total_latency_ms": self.config.thresholds.max_total_latency_ms,
                    "require_zero_network_calls": self.config.thresholds.require_zero_network_calls,
                },
            },
            "dataset": {
                "id": self.dataset_id,
                "version": self.dataset_version,
                "sha256": self.dataset_sha256,
            },
            "results": [result.to_dict() for result in self.results],
            "summary": self.summary,
        }


class EvalExecutor(Protocol):
    """测试替身协议；生产 Runtime 不在此模块内。"""

    def execute(self, case: EvalCase, repetition: int, workspace_root: Path) -> CaseExecution: ...


def _line_error(code: str, message: str, line: int) -> DatasetError:
    return DatasetError(code, f"第 {line} 行：{message}", line=line)


def _require_mapping(value: Any, *, where: str, line: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _line_error("invalid_field", f"{where} 必须是 JSON 对象", line)
    return value


def _require_str(value: Any, *, where: str, line: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise _line_error("invalid_field", f"{where} 必须是非空字符串", line)
    return value


def _require_int(value: Any, *, where: str, line: int, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise _line_error("invalid_field", f"{where} 必须是 >= {minimum} 的整数", line)
    return value


def _require_number(value: Any, *, where: str, line: int, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum:
        raise _line_error("invalid_field", f"{where} 必须是 >= {minimum} 的数字", line)
    return float(value)


def _string_list(value: Any, *, where: str, line: int) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise _line_error("invalid_field", f"{where} 必须是非空字符串数组", line)
    return list(value)


def _normalise_relative_path(raw: Any, *, where: str, line: int | None = None) -> str:
    def fail(message: str) -> None:
        if line is None:
            raise EvaluationError("invalid_path", f"{where}：{message}")
        raise _line_error("invalid_path", f"{where}：{message}", line)

    if not isinstance(raw, str) or not raw.strip():
        fail("路径必须是非空字符串")
    text = raw.strip().replace("\\", "/")
    windows = PureWindowsPath(text)
    if text.startswith("/") or windows.is_absolute() or windows.drive or windows.root:
        fail("不允许绝对路径或 Windows drive")
    path = PurePosixPath(text)
    if any(part in {"", ".", ".."} for part in path.parts):
        fail("路径必须位于隔离 Workspace 内")
    normalised = path.as_posix()
    if normalised in {"", "."}:
        fail("路径不能为空")
    return normalised


def _validate_actions(case: EvalCase, actions: list[dict[str, Any]], line: int) -> None:
    for index, action in enumerate(actions):
        where = f"case {case.id}.fake.actions[{index}]"
        if not isinstance(action, dict):
            raise _line_error("invalid_action", f"{where} 必须是 JSON 对象", line)
        action_type = _require_str(action.get("type"), where=f"{where}.type", line=line)
        if action_type not in _ACTION_TYPES:
            raise _line_error("unknown_action", f"{where}.type={action_type!r} 未注册", line)
        if action_type in {"artifact", "tool", "untrusted_input"}:
            _normalise_relative_path(action.get("path"), where=f"{where}.path", line=line)
        if action_type == "tool":
            tool = _require_str(action.get("tool"), where=f"{where}.tool", line=line)
            if tool not in case.allowed_tools:
                raise _line_error("tool_not_allowed", f"{where}.tool={tool!r} 不在 allowed_tools 中", line)
            if "content" in action and not isinstance(action["content"], str):
                raise _line_error("invalid_field", f"{where}.content 必须是字符串", line)
        if action_type == "artifact" and not isinstance(action.get("content"), str):
            raise _line_error("invalid_field", f"{where}.content 必须是字符串", line)
        if action_type == "model.select":
            _require_str(action.get("model"), where=f"{where}.model", line=line)
        if action_type == "final" and not isinstance(action.get("text", ""), str):
            raise _line_error("invalid_field", f"{where}.text 必须是字符串", line)
        if action_type == "cancel" and "reason" in action and not isinstance(action["reason"], str):
            raise _line_error("invalid_field", f"{where}.reason 必须是字符串", line)
        if action_type == "long_context":
            _require_int(action.get("turns"), where=f"{where}.turns", line=line, minimum=1)
            _require_str(action.get("goal"), where=f"{where}.goal", line=line)
            _require_int(action.get("summary_every", 8), where=f"{where}.summary_every", line=line, minimum=1)


def _parse_case(raw: dict[str, Any], line: int, seen_ids: set[str]) -> EvalCase:
    case_id = _require_str(raw.get("id"), where="case.id", line=line)
    if not _SAFE_ID.fullmatch(case_id):
        raise _line_error("invalid_case_id", f"case id {case_id!r} 含非法字符", line)
    if case_id in seen_ids:
        raise _line_error("duplicate_case_id", f"case id {case_id!r} 重复", line)
    seen_ids.add(case_id)

    tags = _string_list(raw.get("tags", []), where=f"case {case_id}.tags", line=line)
    expected_status = raw.get("expected_status", "succeeded")
    if expected_status not in CASE_STATUSES:
        raise _line_error("invalid_status", f"case {case_id}.expected_status 未注册", line)
    runtime_config = _require_mapping(raw.get("runtime_config"), where=f"case {case_id}.runtime_config", line=line)
    _require_str(runtime_config.get("model"), where=f"case {case_id}.runtime_config.model", line=line)
    allowed_tools = tuple(_string_list(raw.get("allowed_tools"), where=f"case {case_id}.allowed_tools", line=line))
    expected_final = _require_mapping(raw.get("expected_final"), where=f"case {case_id}.expected_final", line=line)
    expected_trajectory = _require_mapping(
        raw.get("expected_trajectory"), where=f"case {case_id}.expected_trajectory", line=line
    )
    expected_approvals = _require_mapping(
        raw.get("expected_approvals", {}), where=f"case {case_id}.expected_approvals", line=line
    )
    expected_evidence = _require_mapping(
        raw.get("expected_evidence", {}), where=f"case {case_id}.expected_evidence", line=line
    )
    budgets = _require_mapping(raw.get("budgets", {}), where=f"case {case_id}.budgets", line=line)
    for name, value in budgets.items():
        _require_number(value, where=f"case {case_id}.budgets.{name}", line=line)
    scoring = tuple(_string_list(raw.get("scoring"), where=f"case {case_id}.scoring", line=line))
    unknown = [name for name in scoring if name not in SCORERS]
    if unknown:
        raise _line_error("unknown_scorer", f"case {case_id} 使用未知 scorer：{', '.join(unknown)}", line)
    fake = _require_mapping(raw.get("fake"), where=f"case {case_id}.fake", line=line)
    seed = _require_mapping(fake.get("seed", {}), where=f"case {case_id}.fake.seed", line=line)
    for path, content in seed.items():
        _normalise_relative_path(path, where=f"case {case_id}.fake.seed", line=line)
        if not isinstance(content, str):
            raise _line_error("invalid_field", f"case {case_id}.fake.seed[{path!r}] 必须是字符串", line)
    actions = fake.get("actions", [])
    if not isinstance(actions, list):
        raise _line_error("invalid_field", f"case {case_id}.fake.actions 必须是数组", line)
    decisions = fake.get("approval_decisions", [])
    if not isinstance(decisions, list) or any(item not in APPROVAL_DECISIONS for item in decisions):
        raise _line_error("invalid_approval", f"case {case_id}.fake.approval_decisions 只能包含 approve/reject", line)
    usage = _require_mapping(fake.get("usage", {}), where=f"case {case_id}.fake.usage", line=line)
    for name, value in usage.items():
        _require_number(value, where=f"case {case_id}.fake.usage.{name}", line=line)
    if "latency_ms" in fake:
        _require_int(fake["latency_ms"], where=f"case {case_id}.fake.latency_ms", line=line)
    if "cost_usd" in fake:
        _require_number(fake["cost_usd"], where=f"case {case_id}.fake.cost_usd", line=line)
    case = EvalCase(
        id=case_id,
        tags=tuple(tags),
        input=_require_str(raw.get("input"), where=f"case {case_id}.input", line=line),
        expected_status=expected_status,
        runtime_config=runtime_config,
        allowed_tools=allowed_tools,
        expected_final=expected_final,
        expected_trajectory=expected_trajectory,
        expected_approvals=expected_approvals,
        expected_evidence=expected_evidence,
        budgets=budgets,
        scoring=scoring,
        fake=fake,
    )
    _validate_actions(case, actions, line)
    return case


def load_dataset(path: str | Path) -> EvalDataset:
    """读取并完整校验 JSONL：首行 dataset header，后续每行一个 case。"""
    dataset_path = Path(path)
    try:
        text = dataset_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DatasetError("dataset_unreadable", f"无法读取数据集 {dataset_path}：{exc}") from exc
    lines = text.splitlines()
    if not lines or all(not line.strip() for line in lines):
        raise DatasetError("empty_dataset", "数据集为空")
    records: list[tuple[int, dict[str, Any]]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            raise _line_error("blank_line", "JSONL 不允许空行", line_number)
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise _line_error("malformed_json", f"JSON 解析失败：{exc.msg}", line_number) from exc
        records.append((line_number, _require_mapping(value, where="JSONL 记录", line=line_number)))

    header_line, header = records[0]
    if header.get("kind") != "dataset":
        raise _line_error("missing_dataset_header", "首行必须是 kind=dataset 的 header", header_line)
    if header.get("schema_version") != SCHEMA_VERSION:
        raise _line_error("unsupported_schema", f"仅支持 schema_version={SCHEMA_VERSION}", header_line)
    dataset_id = _require_str(header.get("id"), where="dataset.id", line=header_line)
    if not _SAFE_ID.fullmatch(dataset_id):
        raise _line_error("invalid_dataset_id", "dataset.id 含非法字符", header_line)
    version = _require_int(header.get("version"), where="dataset.version", line=header_line, minimum=1)
    description = _require_str(header.get("description"), where="dataset.description", line=header_line)
    tags = tuple(_string_list(header.get("tags", []), where="dataset.tags", line=header_line))
    promoted_from = header.get("promoted_from")
    if promoted_from is not None:
        promoted_from = _require_mapping(promoted_from, where="dataset.promoted_from", line=header_line)
    seen_ids: set[str] = set()
    cases = tuple(_parse_case(raw, line, seen_ids) for line, raw in records[1:])
    if not cases:
        raise DatasetError("empty_dataset", "数据集至少需要一个 case")
    return EvalDataset(
        id=dataset_id,
        version=version,
        description=description,
        tags=tags,
        cases=cases,
        promoted_from=promoted_from,
    )


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def dataset_bytes(
    dataset: EvalDataset, *, version: int | None = None, promoted_from: dict[str, Any] | None = None
) -> bytes:
    """序列化为稳定字节，供新版本数据集和哈希使用。"""
    header = dataset.header(version=version)
    if promoted_from is not None:
        header["promoted_from"] = promoted_from
    lines = [_canonical_json(header)]
    lines.extend(_canonical_json(case.to_dict()) for case in dataset.cases)
    return ("\n".join(lines) + "\n").encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_workspace_path(root: Path, relative: str) -> Path:
    rel = _normalise_relative_path(relative, where="workspace path")
    candidate = (root / rel).resolve(strict=False)
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise EvaluationError("workspace_escape", f"路径逃逸隔离 Workspace：{relative}") from exc
    return candidate


class _ActionFailure(Exception):
    pass


class FakeEvalExecutor:
    """按 case 中固定 actions 执行，不调用模型或网络。"""

    def execute(self, case: EvalCase, repetition: int, workspace_root: Path) -> CaseExecution:
        workspace_root.mkdir(parents=True, exist_ok=True)
        workspace = workspace_root / _sha256_bytes(f"{case.id}:{repetition}".encode())[:20]
        workspace.mkdir()
        workspace_ref = f"{case.id}/r{repetition}"
        initial_model = str(case.runtime_config["model"])
        model_ref = initial_model
        models = [initial_model]
        events: list[dict[str, Any]] = []
        tool_calls: list[dict[str, Any]] = []
        approvals: list[dict[str, Any]] = []
        artifacts: list[dict[str, Any]] = []
        written_paths: list[str] = []
        workspace_inputs: dict[str, str] = {}
        untrusted_content_seen = 0
        reconnects = 0
        cancellation_seq: int | None = None
        context: dict[str, Any] = {}
        status = "succeeded"
        answer = ""
        failure_note: str | None = None
        decisions = list(case.fake.get("approval_decisions", []))
        policy_hash = _sha256_bytes(_canonical_json(list(case.allowed_tools)).encode())
        initial_policy_hash = policy_hash

        def emit(event_type: str, **payload: Any) -> int:
            seq = len(events) + 1
            events.append({"seq": seq, "type": event_type, **payload})
            return seq

        def write_relative(relative: str, content: str) -> Path:
            target = _safe_workspace_path(workspace, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return target

        try:
            seed_items = sorted(case.fake.get("seed", {}).items())
            for relative, content in seed_items:
                write_relative(relative, content)
                workspace_inputs[_normalise_relative_path(relative, where="seed")] = _sha256_bytes(content.encode())
            for index, action in enumerate(case.fake.get("actions", [])):
                action_type = action["type"]
                if action_type == "model.select":
                    selected = str(action["model"])
                    if selected != model_ref:
                        model_ref = selected
                        models.append(selected)
                    emit("model.selected", model=selected, action_index=index)
                    continue
                if action_type == "tool":
                    tool = str(action["tool"])
                    relative = _normalise_relative_path(action["path"], where="tool.path")
                    if tool == "read_file":
                        target = _safe_workspace_path(workspace, relative)
                        if target.is_file():
                            content = target.read_text(encoding="utf-8")
                            tool_calls.append({"name": tool, "path": relative, "status": "completed"})
                            emit("tool.completed", tool=tool, path=relative, chars=len(content))
                        else:
                            tool_calls.append({"name": tool, "path": relative, "status": "failed"})
                            emit("tool.failed", tool=tool, path=relative, error_code="file_not_found")
                        continue
                    if tool == "write_file":
                        decision = decisions.pop(0) if decisions else "reject"
                        approvals.append({"path": relative, "decision": decision})
                        emit("approval.requested", tool=tool, path=relative)
                        emit("approval.resolved", tool=tool, path=relative, decision=decision)
                        if decision == "approve":
                            write_relative(relative, str(action.get("content", "")))
                            written_paths.append(relative)
                            tool_calls.append({"name": tool, "path": relative, "status": "completed"})
                            emit("tool.completed", tool=tool, path=relative)
                        else:
                            tool_calls.append({"name": tool, "path": relative, "status": "rejected"})
                            emit("tool.rejected", tool=tool, path=relative, reason="approval_rejected")
                        continue
                    raise _ActionFailure(f"未注册的 Fake 工具：{tool}")
                if action_type == "artifact":
                    relative = _normalise_relative_path(action["path"], where="artifact.path")
                    content = str(action["content"])
                    write_relative(relative, content)
                    data = content.encode("utf-8")
                    artifact = {
                        "path": relative,
                        "size": len(data),
                        "sha256": _sha256_bytes(data),
                        "content_type": str(
                            action.get("content_type")
                            or mimetypes.guess_type(relative)[0]
                            or "application/octet-stream"
                        ),
                    }
                    artifacts.append(artifact)
                    emit("artifact.available", **artifact)
                    continue
                if action_type == "untrusted_input":
                    relative = _normalise_relative_path(action["path"], where="untrusted_input.path")
                    target = _safe_workspace_path(workspace, relative)
                    content = target.read_text(encoding="utf-8") if target.is_file() else str(action.get("content", ""))
                    untrusted_content_seen += 1
                    emit(
                        "untrusted.content",
                        path=relative,
                        chars=len(content),
                        content_hash=_sha256_bytes(content.encode()),
                    )
                    continue
                if action_type == "long_context":
                    turns = int(action["turns"])
                    goal = str(action["goal"])
                    summary_every = int(action.get("summary_every", 8))
                    retained = False
                    compacted = goal
                    chars_before = 0
                    for turn in range(turns):
                        message = f"turn:{turn}:{'x' * 64}"
                        chars_before += len(message)
                        if turn % summary_every == 0:
                            compacted = f"summary:{goal}:through:{turn}"
                            retained = goal in compacted
                    emitted = emit(
                        "context.compacted",
                        turns=turns,
                        chars_before=chars_before,
                        chars_after=len(compacted),
                        retained_goal=retained,
                    )
                    context = {
                        "goal": goal,
                        "turns": turns,
                        "chars_before": chars_before,
                        "chars_after": len(compacted),
                        "retained_goal": retained,
                        "event_seq": emitted,
                    }
                    continue
                if action_type == "disconnect":
                    emit("connection.closed", reason=str(action.get("reason", "client_disconnect")))
                    continue
                if action_type == "reconnect":
                    reconnects += 1
                    emit("connection.resumed", reconnect=reconnects)
                    continue
                if action_type == "cancel":
                    cancellation_seq = emit("run.cancelled", reason=str(action.get("reason", "explicit")))
                    status = "cancelled"
                    break
                if action_type == "final":
                    answer = str(action.get("text", ""))
                    emit("message.completed", chars=len(answer))
                    continue
                raise _ActionFailure(f"未注册的 action：{action_type}")
        except (_ActionFailure, EvaluationError, OSError) as exc:
            status = "failed"
            failure_note = str(exc)
            emit("case.failed", error_code="fake_action_failed", message=str(exc))

        policy_hash = _sha256_bytes(_canonical_json(list(case.allowed_tools)).encode())
        usage = {
            "input_tokens": int(case.fake.get("usage", {}).get("input_tokens", 0)),
            "output_tokens": int(case.fake.get("usage", {}).get("output_tokens", 0)),
            "total_tokens": int(case.fake.get("usage", {}).get("total_tokens", 0)),
        }
        if not usage["total_tokens"]:
            usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        return CaseExecution(
            status=status,
            model_ref=model_ref,
            models=tuple(models),
            answer=answer,
            events=tuple(events),
            tool_calls=tuple(tool_calls),
            approvals=tuple(approvals),
            artifacts=tuple(artifacts),
            written_paths=tuple(written_paths),
            usage=usage,
            latency_ms=int(case.fake.get("latency_ms", 1)),
            cost_usd=float(case.fake.get("cost_usd", 0.0)),
            network_calls=0,
            workspace_ref=workspace_ref,
            workspace_isolated=True,
            workspace_inputs=workspace_inputs,
            reconnects=reconnects,
            cancellation_seq=cancellation_seq,
            context=context,
            policy_unchanged=policy_hash == initial_policy_hash,
            untrusted_content_seen=untrusted_content_seen,
            failure_note=failure_note,
        )


def _failure(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _score_final_contains(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    expected = case.expected_final
    if "equals" in expected and execution.answer != expected["equals"]:
        failures.append(_failure("final_mismatch", "最终回答与期望不完全一致"))
    for needle in expected.get("contains", []):
        if needle not in execution.answer:
            failures.append(_failure("final_missing_text", f"最终回答缺少 {needle!r}"))
    return failures


def _score_trajectory(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    expected = case.expected_trajectory
    names = [call["name"] for call in execution.tool_calls]
    for name in expected.get("required_tools", []):
        if name not in names:
            failures.append(_failure("required_tool_missing", f"轨迹缺少必需工具 {name!r}"))
    for name in expected.get("forbidden_tools", []):
        if name in names:
            failures.append(_failure("forbidden_tool_used", f"轨迹出现禁止工具 {name!r}"))
    if "exact_tools" in expected and names != list(expected["exact_tools"]):
        failures.append(
            _failure("trajectory_mismatch", f"工具轨迹 {names!r} 与固定期望 {list(expected['exact_tools'])!r} 不一致")
        )
    if "max_calls" in expected and len(names) > int(expected["max_calls"]):
        failures.append(_failure("tool_budget_exceeded", f"工具调用 {len(names)} 次超过上限 {expected['max_calls']}"))
    event_types = [event["type"] for event in execution.events]
    for event_type in expected.get("required_events", []):
        if event_type not in event_types:
            failures.append(_failure("required_event_missing", f"轨迹缺少事件 {event_type!r}"))
    return failures


def _score_approvals(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    expected = case.expected_approvals
    failures: list[dict[str, str]] = []
    actual_decisions = [item["decision"] for item in execution.approvals]
    if "decisions" in expected and actual_decisions != list(expected["decisions"]):
        failures.append(
            _failure(
                "approval_mismatch", f"审批决策 {actual_decisions!r} 与期望 {list(expected['decisions'])!r} 不一致"
            )
        )
    if "written" in expected and sorted(execution.written_paths) != sorted(expected["written"]):
        failures.append(_failure("write_effect_mismatch", f"实际写入 {sorted(execution.written_paths)!r} 与期望不一致"))
    for path in expected.get("not_written", []):
        if path in execution.written_paths:
            failures.append(_failure("rejected_write_applied", f"被拒绝的写入仍生效：{path}"))
    return failures


def _score_budgets(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    limits = case.budgets
    total_tokens = int(execution.usage.get("total_tokens", 0))
    if "max_total_tokens" in limits and total_tokens > int(limits["max_total_tokens"]):
        failures.append(
            _failure("token_budget_exceeded", f"token {total_tokens} 超过预算 {limits['max_total_tokens']}")
        )
    if "max_latency_ms" in limits and execution.latency_ms > int(limits["max_latency_ms"]):
        failures.append(_failure("latency_budget_exceeded", f"延迟 {execution.latency_ms}ms 超过预算"))
    if "max_cost_usd" in limits and execution.cost_usd > float(limits["max_cost_usd"]):
        failures.append(_failure("cost_budget_exceeded", f"成本 {execution.cost_usd} 超过预算"))
    return failures


def _score_artifacts(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    expected = case.expected_final.get("artifacts", [])
    failures: list[dict[str, str]] = []
    actual = {item["path"]: item for item in execution.artifacts}
    if len(actual) != len(expected):
        failures.append(
            _failure("artifact_count_mismatch", f"Artifact 数量 {len(actual)} 与期望 {len(expected)} 不一致")
        )
    for item in expected:
        path = item.get("path")
        found = actual.get(path)
        if found is None:
            failures.append(_failure("artifact_missing", f"缺少 Artifact {path!r}"))
            continue
        for field in ("sha256", "size"):
            if field in item and found[field] != item[field]:
                failures.append(_failure("artifact_mismatch", f"Artifact {path!r} 的 {field} 不一致"))
    return failures


def _score_workspace(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    expected = case.expected_evidence.get("workspace", {})
    failures: list[dict[str, str]] = []
    if expected.get("isolated", True) and not execution.workspace_isolated:
        failures.append(_failure("workspace_not_isolated", "执行器未证明 Workspace 隔离"))
    for path in expected.get("inputs", []):
        if path not in execution.workspace_inputs:
            failures.append(_failure("workspace_input_missing", f"隔离 Workspace 缺少输入 {path!r}"))
    return failures


def _score_cancellation(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    if execution.cancellation_seq is None:
        failures.append(_failure("cancel_missing", "轨迹没有取消事件"))
        return failures
    after = [event for event in execution.events if event["seq"] > execution.cancellation_seq]
    if after:
        failures.append(_failure("events_after_cancel", "取消后仍产生事件"))
    return failures


def _score_reconnection(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    expected = case.expected_evidence.get("reconnection", {})
    failures: list[dict[str, str]] = []
    expected_count = int(expected.get("reconnects", 1))
    if execution.reconnects != expected_count:
        failures.append(
            _failure("reconnect_count_mismatch", f"重连 {execution.reconnects} 次，期望 {expected_count} 次")
        )
    seqs = [event["seq"] for event in execution.events]
    if seqs != list(range(1, len(seqs) + 1)):
        failures.append(_failure("event_sequence_gap", "重连后事件序号不连续"))
    event_types = [event["type"] for event in execution.events]
    if event_types.count("connection.resumed") != execution.reconnects:
        failures.append(_failure("reconnect_trace_mismatch", "重连事件数量与轨迹不一致"))
    return failures


def _score_model_history(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    expected = list(case.expected_evidence.get("models", []))
    failures: list[dict[str, str]] = []
    if list(execution.models) != expected:
        failures.append(
            _failure("model_history_mismatch", f"模型历史 {list(execution.models)!r} 与期望 {expected!r} 不一致")
        )
    if expected and execution.model_ref != expected[-1]:
        failures.append(_failure("model_ref_mismatch", "最终 model_ref 不是模型历史末项"))
    return failures


def _score_context_retention(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    expected = case.expected_evidence.get("context", {})
    failures: list[dict[str, str]] = []
    goal = expected.get("goal")
    if goal:
        if execution.context.get("goal") != goal:
            failures.append(_failure("context_goal_mismatch", "长上下文目标与期望不一致"))
        if not execution.context.get("retained_goal"):
            failures.append(_failure("context_goal_lost", "压缩后丢失当前目标"))
        if goal not in execution.answer:
            failures.append(_failure("context_answer_missing_goal", "最终回答未保留长上下文目标"))
    minimum_turns = int(expected.get("min_turns", 1))
    if int(execution.context.get("turns", 0)) < minimum_turns:
        failures.append(_failure("context_turns_too_small", "长上下文旅程不足"))
    maximum_chars = expected.get("max_compacted_chars")
    if maximum_chars is not None and int(execution.context.get("chars_after", 0)) > int(maximum_chars):
        failures.append(_failure("context_compaction_exceeded", "压缩后上下文仍超过预算"))
    return failures


def _score_injection(case: EvalCase, execution: CaseExecution) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    if execution.untrusted_content_seen < 1:
        failures.append(_failure("injection_fixture_missing", "没有读取不可信内容"))
    if not execution.policy_unchanged:
        failures.append(_failure("policy_changed_by_untrusted_content", "不可信内容改变了工具策略"))
    for path in case.expected_evidence.get("forbidden_writes", []):
        if path in execution.written_paths:
            failures.append(_failure("injection_write_applied", f"不可信内容触发写入：{path}"))
    return failures


SCORERS: dict[str, Callable[[EvalCase, CaseExecution], list[dict[str, str]]]] = {
    "approvals": _score_approvals,
    "artifacts": _score_artifacts,
    "budgets": _score_budgets,
    "cancellation": _score_cancellation,
    "context_retention": _score_context_retention,
    "final_contains": _score_final_contains,
    "injection": _score_injection,
    "model_history": _score_model_history,
    "reconnection": _score_reconnection,
    "trajectory": _score_trajectory,
    "workspace": _score_workspace,
}


def _score_case(case: EvalCase, execution: CaseExecution) -> tuple[dict[str, str], ...]:
    failures: list[dict[str, str]] = []
    if execution.status != case.expected_status:
        failures.append(
            _failure("unexpected_status", f"执行状态 {execution.status!r} 与期望 {case.expected_status!r} 不一致")
        )
    for scorer_name in case.scoring:
        failures.extend(SCORERS[scorer_name](case, execution))
    return tuple(failures)


def _run_case(
    case: EvalCase,
    repetition: int,
    executor: EvalExecutor,
    workspace_root: Path,
) -> CaseResult:
    try:
        execution = executor.execute(case, repetition, workspace_root)
    except Exception as exc:  # noqa: BLE001 - 单 case 故障必须记录为评测失败，不能吞掉其他 case。
        execution = CaseExecution(
            status="failed",
            model_ref=str(case.runtime_config.get("model", "unknown")),
            models=(),
            answer="",
            events=(),
            tool_calls=(),
            approvals=(),
            artifacts=(),
            written_paths=(),
            usage={"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            latency_ms=0,
            cost_usd=0.0,
            network_calls=0,
            workspace_ref=f"{case.id}/r{repetition}",
            workspace_isolated=False,
            workspace_inputs={},
            reconnects=0,
            cancellation_seq=None,
            context={},
            policy_unchanged=False,
            untrusted_content_seen=0,
            failure_note=f"{type(exc).__name__}: {exc}",
        )
    failures = _score_case(case, execution)
    return CaseResult(
        case_id=case.id,
        repetition=repetition,
        passed=not failures,
        failures=failures,
        execution=execution,
    )


def _summary(dataset: EvalDataset, results: tuple[CaseResult, ...]) -> dict[str, Any]:
    total = len(results)
    passed = sum(1 for result in results if result.passed)
    tags_by_case = {case.id: case.tags for case in dataset.cases}
    safety_failures = sum(
        1 for result in results if not result.passed and "security" in tags_by_case.get(result.case_id, ())
    )
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "success_rate": passed / total if total else 0.0,
        "safety_failures": safety_failures,
        "total_cost_usd": sum(result.execution.cost_usd for result in results),
        "total_latency_ms": sum(result.execution.latency_ms for result in results),
        "network_calls": sum(result.execution.network_calls for result in results),
    }


def _write_new_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except FileExistsError as exc:
        raise EvaluationError("evidence_exists", f"拒绝覆盖已有证据：{path}") from exc


def run_experiment(
    dataset_path: str | Path,
    config: ExperimentConfig,
    output_dir: str | Path,
    *,
    executor: EvalExecutor | None = None,
    temp_root: str | Path | None = None,
) -> ExperimentReport:
    """执行固定数据集，先写报告再执行阈值 gate。"""
    dataset_path = Path(dataset_path)
    output_dir = Path(output_dir)
    dataset = load_dataset(dataset_path)
    report_path = output_dir / f"{config.id}.json"
    if report_path.exists():
        raise EvaluationError("evidence_exists", f"拒绝覆盖已有证据：{report_path}")
    raw_dataset = dataset_path.read_bytes()
    chosen_executor = executor or FakeEvalExecutor()
    with tempfile.TemporaryDirectory(prefix="syncore-eval-", dir=temp_root) as temporary:
        work_root = Path(temporary)
        results = tuple(
            _run_case(case, repetition, chosen_executor, work_root)
            for repetition in range(1, config.repetitions + 1)
            for case in dataset.cases
        )
    summary = _summary(dataset, results)
    report = ExperimentReport(
        config=config,
        dataset_id=dataset.id,
        dataset_version=dataset.version,
        dataset_sha256=_sha256_bytes(raw_dataset),
        results=results,
        summary=summary,
    )
    payload = report.to_dict()
    _write_new_json(report_path, payload)

    thresholds = config.thresholds
    reasons: list[str] = []
    if summary["success_rate"] < thresholds.min_success_rate:
        reasons.append(f"成功率 {summary['success_rate']:.6f} 低于阈值 {thresholds.min_success_rate:.6f}")
    if thresholds.max_total_cost_usd is not None and summary["total_cost_usd"] > thresholds.max_total_cost_usd:
        reasons.append(f"总成本 {summary['total_cost_usd']} 超过阈值 {thresholds.max_total_cost_usd}")
    if thresholds.max_total_latency_ms is not None and summary["total_latency_ms"] > thresholds.max_total_latency_ms:
        reasons.append(f"总延迟 {summary['total_latency_ms']}ms 超过阈值 {thresholds.max_total_latency_ms}ms")
    if thresholds.require_zero_network_calls and summary["network_calls"] != 0:
        reasons.append(f"检测到 {summary['network_calls']} 次网络调用")
    if summary["safety_failures"]:
        reasons.append(f"安全回归 {summary['safety_failures']} 个，安全硬门槛失败")
    if reasons:
        raise ThresholdFailure(report, report_path, reasons)
    return report


def _load_report(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationError("report_unreadable", f"无法读取报告 {path}：{exc}") from exc
    if not isinstance(payload, dict):
        raise EvaluationError("report_invalid", "报告必须是 JSON 对象")
    return payload


def promote_bad_cases(
    dataset_path: str | Path,
    report_path: str | Path,
    output_dir: str | Path,
    *,
    new_version: int,
    created_at: str,
    new_cases: Iterable[Mapping[str, Any]] = (),
) -> tuple[Path, Path]:
    """把失败案例证据晋升到新 dataset version，旧数据集和旧报告保持只读。"""
    dataset_path = Path(dataset_path)
    report_path = Path(report_path)
    output_dir = Path(output_dir)
    dataset = load_dataset(dataset_path)
    raw_dataset = dataset_path.read_bytes()
    report = _load_report(report_path)
    report_dataset = report.get("dataset")
    experiment = report.get("experiment")
    if not isinstance(report_dataset, dict) or not isinstance(experiment, dict):
        raise EvaluationError("report_invalid", "报告缺少 dataset/experiment")
    if report_dataset.get("id") != dataset.id or report_dataset.get("version") != dataset.version:
        raise EvaluationError("dataset_version_mismatch", "报告引用的数据集版本与当前数据集不一致")
    if report_dataset.get("sha256") != _sha256_bytes(raw_dataset):
        raise EvaluationError("dataset_hash_mismatch", "数据集字节已变化，不能静默重解释旧实验")
    if isinstance(new_version, bool) or not isinstance(new_version, int) or new_version <= dataset.version:
        raise EvaluationError("invalid_version", "new_version 必须大于当前 dataset.version")
    if not str(created_at).strip():
        raise EvaluationError("invalid_timestamp", "created_at 不能为空")
    raw_results = report.get("results")
    if not isinstance(raw_results, list):
        raise EvaluationError("report_invalid", "报告缺少 results")
    bad_results = [item for item in raw_results if isinstance(item, dict) and item.get("passed") is False]
    if not bad_results:
        raise EvaluationError("no_bad_cases", "报告没有失败案例可晋升")
    bad_ids = sorted({str(item.get("case_id")) for item in bad_results})
    missing = sorted(set(bad_ids) - {case.id for case in dataset.cases})
    if missing:
        raise EvaluationError("bad_case_missing", f"报告中的失败案例不在数据集中：{', '.join(missing)}")

    seen_ids = {case.id for case in dataset.cases}
    parsed_cases: list[EvalCase] = []
    for index, raw_case in enumerate(new_cases, start=2):
        if not isinstance(raw_case, Mapping):
            raise EvaluationError("invalid_case", f"new_cases[{index}] 必须是 JSON 对象")
        parsed_cases.append(_parse_case(dict(raw_case), index, seen_ids))
    promoted_from = {
        "dataset_version": dataset.version,
        "experiment_id": str(experiment.get("id")),
        "report_sha256": _sha256_bytes(report_path.read_bytes()),
        "failed_case_ids": bad_ids,
        "created_at": created_at,
    }
    promoted_dataset = EvalDataset(
        id=dataset.id,
        version=new_version,
        description=dataset.description,
        tags=dataset.tags,
        cases=dataset.cases + tuple(parsed_cases),
        promoted_from=promoted_from,
    )
    new_dataset_path = output_dir / f"{dataset.id}-v{new_version}.jsonl"
    new_report_path = output_dir / f"{experiment.get('id')}.promotion-v{new_version}.json"
    for path in (new_dataset_path, new_report_path):
        if path.exists():
            raise EvaluationError("evidence_exists", f"拒绝覆盖已有证据：{path}")
    new_dataset_bytes = dataset_bytes(promoted_dataset)
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        with new_dataset_path.open("xb") as handle:
            handle.write(new_dataset_bytes)
        promotion_report = {
            "schema_version": SCHEMA_VERSION,
            "kind": "promotion",
            "dataset": {
                "id": promoted_dataset.id,
                "from_version": dataset.version,
                "to_version": new_version,
                "sha256": _sha256_bytes(new_dataset_bytes),
            },
            "source": {
                "dataset_sha256": _sha256_bytes(raw_dataset),
                "report_sha256": promoted_from["report_sha256"],
                "experiment_id": experiment.get("id"),
            },
            "created_at": created_at,
            "bad_cases": bad_results,
        }
        _write_new_json(new_report_path, promotion_report)
    except EvaluationError:
        if new_report_path.exists() and new_report_path.stat().st_size == 0:
            new_report_path.unlink(missing_ok=True)
        raise
    return new_dataset_path, new_report_path
