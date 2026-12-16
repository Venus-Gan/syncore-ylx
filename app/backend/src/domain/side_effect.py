"""Shell 等外部副作用的逐调用账本事实与合法迁移。

本模块只表达领域规则：一次调用从 accepted 到 started，再由真实调用结果证据
进入 completed/failed，缺少确定结果时为 unknown。取消或超时本身不等于副作用
已停止，也不能被改写成成功或失败。持久化、恢复与对账消费这些规则，不另建
第二份状态判断。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


def tool_result_unknown(payload: Mapping[str, Any]) -> bool:
    """显式未知或运行时合成的缺失结果都不能证明调用已结算。"""
    return bool(payload.get("unknown_side_effects")) or payload.get("error_code") == "tool_incomplete"


SIDE_EFFECT_STATUSES = ("accepted", "started", "completed", "failed", "unknown")
TERMINAL_SIDE_EFFECT_STATUSES = frozenset({"completed", "failed", "unknown"})
SIDE_EFFECT_SETTLEMENT_RESULTS = ("no_effect", "handled", "abandoned")
SIDE_EFFECT_TRANSITIONS: dict[str, frozenset[str]] = {
    "accepted": frozenset({"started"}),
    "started": frozenset({"completed", "failed", "unknown"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "unknown": frozenset(),
}
# 这些错误码表示执行证据本身不可信；其余（例如 spool 登记失败）不改变进程结果。
_EVIDENCE_ERRORS = frozenset(
    {
        "execution_start_failed",
        "execution_drain_timeout",
        "execution_stream_failed",
        "execution_terminal_missing",
        "execution_terminal_mismatch",
        "execution_unsettled",
    }
)
_LINK_ID = re.compile(r"[a-zA-Z0-9_.:-]{1,128}")


def file_arguments_hash(args: dict) -> str:
    """绑定实际 handler 参数，审批快照仅保存摘要。"""
    encoded = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class FileRelease:
    interrupt_id: str
    arguments_hash: str


@dataclass(frozen=True, slots=True)
class ReplayConfirmation:
    """单独的人类确认，精确绑定已对账的旧调用和本次受理，普通审批不产生此授权。"""

    source_id: str
    target_id: str
    action_hash: str
    actor: str


@dataclass(frozen=True, slots=True)
class SideEffectResult:
    """随结果事件提交的账本写入请求，固定原调用身份，不能借用当前 Attempt。"""

    run_id: str
    attempt_id: str
    tool_call_id: str
    tool: str
    status: str
    summary: dict
    unknown_reason: str | None
    evidence_ref: str
    execution_id: str | None = None


@dataclass(frozen=True, slots=True)
class SideEffectSettlement:
    """用户对单条未知调用提交的结论，时间与原始证据由 Host 补齐。"""

    actor: str
    result: str
    note: str | None = None


class SideEffectError(ValueError):
    """可映射到稳定错误码的账本失败；不泄露命令正文或 Host 路径。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def checked_side_effect_status(value: Any) -> str:
    if value not in SIDE_EFFECT_STATUSES:
        raise SideEffectError("side_effect_status_invalid", "未知的副作用状态")
    return str(value)


def assert_side_effect_transition(current: str, target: str) -> bool:
    """只允许 accepted → started → 终态；任何回退或跨级迁移都拒绝。"""
    checked_side_effect_status(current)
    checked_side_effect_status(target)
    if target not in SIDE_EFFECT_TRANSITIONS[current]:
        raise SideEffectError(
            "side_effect_transition_invalid",
            f"副作用状态不能从 {current} 迁移到 {target}",
        )
    return True


def checked_settlement_result(value: Any) -> str:
    if value not in SIDE_EFFECT_SETTLEMENT_RESULTS:
        raise SideEffectError("side_effect_settlement_invalid", "未知的对账结果")
    return str(value)


def side_effect_id(run_id: str, attempt_id: str, tool_call_id: str) -> str:
    """同一 Run/Attempt/tool_call 的稳定账本 ID；重放同一调用不会产生第二行。"""
    for name, value in (("run_id", run_id), ("attempt_id", attempt_id), ("tool_call_id", tool_call_id)):
        if not isinstance(value, str) or not _LINK_ID.fullmatch(value):
            raise SideEffectError("side_effect_context_invalid", f"无效的 {name}")
    digest = hashlib.sha256(f"{run_id}\x1f{attempt_id}\x1f{tool_call_id}".encode()).hexdigest()
    return "se-" + digest[:20]


def terminal_side_effect_outcome(summary: Mapping[str, Any]) -> tuple[str, str | None]:
    """把一次调用的真实结果摘要折算为 (status, unknown_reason)。

    只有存在确定退出码时才能声称 completed/failed。调用方取消等待不否定
    已核实的退出码，证据缺失或运行时自报未知时保留 unknown。
    """
    error = summary.get("error")
    if isinstance(error, str) and error in _EVIDENCE_ERRORS:
        return "unknown", error
    if error == "execution_cancelled" and (
        summary.get("exit_code") is None or summary.get("cancelled") or summary.get("timed_out")
    ):
        return "unknown", error
    if summary.get("unknown_side_effects") is True:
        return "unknown", "runtime_reported_unknown_side_effects"
    exit_code = summary.get("exit_code")
    if exit_code is None:
        if summary.get("timed_out"):
            return "unknown", "timed_out_without_exit_code"
        if summary.get("cancelled"):
            return "unknown", "cancelled_without_exit_code"
        return "unknown", "exit_code_missing"
    if type(exit_code) is not int:
        return "unknown", "exit_code_invalid"
    return ("completed", None) if exit_code == 0 else ("failed", None)


def merge_evidence(existing: Any, reference: str | None) -> list[str]:
    """证据引用保持有序去重；重复写入同一引用不产生噪音。"""
    refs = [item for item in (existing or []) if isinstance(item, str)]
    if isinstance(reference, str) and reference and reference not in refs:
        refs.append(reference)
    return refs
