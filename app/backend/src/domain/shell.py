"""Shell 工具的最小模型输入与精确一次性升级审批。

模型参数在这里收窄，Host 上下文只能由调用方注入；审批载荷保存完整脱敏
command_display 与可复核哈希，不保存原始秘密。B1/B2 的 Host 执行与 Agent 接线在 composition/
runtime adapter 中消费审批后执行，本模块仍不导入 app、persistence 或 execution。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from domain.execution import ExecutionSnapshot
from domain.ownership import RuntimeScope
from domain.policy import SandboxPolicy, policy_hash
from domain.toolchain import ToolchainUnavailable

SHELL_TOOL_NAME = "shell"
SHELL_APPROVAL_TTL = timedelta(minutes=5)
MAX_COMMAND_CHARS = 64 * 1024
MAX_DESCRIPTION_CHARS = 500
MAX_JUSTIFICATION_CHARS = 2000
MAX_DISPLAY_CHARS = 300
Escalation = Literal["workspace_write", "git_write"]
_ALLOWED_ESCALATIONS = frozenset({"workspace_write", "git_write"})
_FORBIDDEN_ESCALATIONS = frozenset(
    {"network", "network_enabled", "enabled", "danger_full_access", "danger-full-access", "root"}
)
_MODEL_FIELDS = frozenset({"command", "description", "workdir", "timeout_ms", "sandbox_permissions", "justification"})
_SHA256 = re.compile(r"[0-9a-f]{64}")
# curl/sshpass/mysql 的短选项无法仅靠值形状可靠识别，命中时整段显示脱敏。
_SENSITIVE_INVOCATION = re.compile(
    r"""(?i)(?:^|[\s;&|])(?:
        curl\b[^\n]*?\s(?:-u\S*|--user(?:=|\s))|
        sshpass\b[^\n]*?\s-p\S*|
        mysql\b[^\n]*?\s(?:-p\S*|--password(?:=|\s))|
        redis-cli\b[^\n]*?\s(?:-a\S*|--pass(?:=|\s))|
        docker\s+login\b[^\n]*?\s-p\S*|
        openssl\b[^\n]*?\s(?:-passin|--passin)(?:=|\s)
    )""",
    re.VERBOSE,
)
_SECRET_TEXT = (
    # URL userinfo（含 token-only 与 username:password）整体移除，保留 scheme 与 host。
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+@"), r"\1[redacted]@"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1[redacted]@"),
    # 自定义认证头与已知 HTTP 敏感头整段覆盖。
    (
        re.compile(r"""(?i)\b(x-(?:[a-z0-9-]+-)?(?:auth|authorization|token|key|secret)[a-z0-9-]*\s*:\s*)[^\r\n'"]*"""),
        r"\1[redacted]",
    ),
    (
        re.compile(r"""(?i)\b((?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*)[^\r\n'"]*"""),
        r"\1[redacted]",
    ),
    # CLI 敏感参数支持 --key value、--key=value 与引号值。
    (
        re.compile(
            r"""(?i)((?:--?)(?:api[-_]?key|access[-_]?key|client[-_]?secret|private[-_]?key|token|secret|password|passwd|authorization|cookie|passin)(?:=|\s+))(?:"[^"]*"|'[^']*'|\S+)"""
        ),
        r"\1[redacted]",
    ),
    # 通用敏感键名允许前缀/后缀（AWS_SECRET_ACCESS_KEY、MY_APP_TOKEN 等）。
    (
        re.compile(
            r"""(?i)\b([A-Za-z0-9_.-]*(?:secret|token|password|passwd|api[_-]?key|private[_-]?key|access[_-]?key|credential|authorization|cookie|session)[A-Za-z0-9_.-]*)\s*(?:[:=]\s*|\s+)(?:"[^"]*"|'[^']*'|[^\s,;]+)"""
        ),
        r"\1=[redacted]",
    ),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1[redacted]"),
    (re.compile(r"sk-[A-Za-z0-9_-]{4,}"), "[redacted]"),
)


class ShellApprovalError(ValueError):
    """可映射到工具错误的稳定失败；不泄露 Host 路径或命令正文。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _required_text(value: Any, field: str, *, max_chars: int, single_line: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ShellApprovalError("shell_input_invalid", f"{field} 必须是非空字符串")
    if len(value) > max_chars:
        raise ShellApprovalError("shell_input_invalid", f"{field} 超过长度上限")
    if "\x00" in value or (single_line and ("\n" in value or "\r" in value)):
        raise ShellApprovalError("shell_input_invalid", f"{field} 含非法字符")
    return value


def _required_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ShellApprovalError("shell_context_invalid", f"ShellToolContext.{field} 必须是非空关联 ID")
    return value


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def shell_command_summary(command: str, scope: RuntimeScope) -> str:
    # 先隐藏实际根路径，再做长度限制，避免截断时泄露路径前缀。
    for root in (scope.working_root, scope.runtime_home):
        command = command.replace(str(root), "[path]").replace(root.as_posix(), "[path]")
    # 其他绝对路径也可能指向 Host 目录。保留常用空设备名和相对路径。
    command = re.sub(r"""(?<![\w./])/(?!dev/(?:null|zero)\b)(?=[^/\s'";|&])[^\s'";|&]+""", "[path]", command)
    return display_command(command)


def display_command(value: str, *, truncate: bool = True) -> str:
    return _display(value, truncate=truncate)


def _display(value: str, *, truncate: bool = True) -> str:
    if _SENSITIVE_INVOCATION.search(value):
        return "[redacted]"
    text = value
    for pattern, replacement in _SECRET_TEXT:
        text = pattern.sub(replacement, text)
    if truncate and len(text) > MAX_DISPLAY_CHARS:
        text = text[:MAX_DISPLAY_CHARS] + "…"
    return text


def _aware(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} 必须是带时区的 datetime")
    return value.astimezone(UTC)


def _iso(value: datetime) -> str:
    return _aware(value, "datetime").isoformat()


def _parse_iso(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ShellApprovalError("shell_approval_payload_invalid", "审批 expires_at 缺失")
    try:
        return _aware(datetime.fromisoformat(value), "expires_at")
    except (TypeError, ValueError) as exc:
        raise ShellApprovalError("shell_approval_payload_invalid", "审批 expires_at 无效") from exc


def standing_action_payload(request: ShellToolRequest, context: ShellToolContext) -> dict[str, Any]:
    """standing 命令的动作指纹载荷。

    与升级审批载荷绑定同一批上下文事实（command/cwd/scope/snapshot/policy/
    toolchain/run/attempt/tool_call），但不含审批 TTL 与升级理由，避免把
    一次性审批的有效期语义混入常驻命令。
    """
    if request.requires_approval:
        raise ShellApprovalError("shell_approval_not_required", "升级命令必须使用审批载荷")
    policy = request.effective_policy(context)
    return {
        "version": 1,
        "tool": SHELL_TOOL_NAME,
        "command_sha256": _sha256(request.command),
        "cwd": request.workdir,
        "scope_kind": context.scope.kind,
        "scope_id": context.scope.id,
        "execution_snapshot_id": context.snapshot.execution_snapshot_id,
        "standing_policy_hash": context.snapshot.policy_hash,
        "policy_hash": policy_hash(policy),
        "toolchain_grant_hash": context.snapshot.toolchain_manifest_hash,
        "timeout_ms": request.timeout_ms,
        "run_id": context.run_id,
        "attempt_id": context.attempt_id,
        "tool_call_id": context.tool_call_id,
    }


def standing_action_hash(request: ShellToolRequest, context: ShellToolContext) -> str:
    """standing 命令的动作摘要；与审批 action_hash 使用同一规范化实现。"""
    return shell_action_hash(standing_action_payload(request, context))


def shell_action_hash(payload: Mapping[str, Any]) -> str:
    """审批载荷的唯一指纹；调用方不得自行拼接第二份规范化 JSON。"""
    return _sha256(_canonical_json(dict(payload)))


def shell_command_sha256(command: str) -> str:
    """审批与 ExecutionRequest 必须用同一 command 摘要复核。"""
    if not isinstance(command, str) or not command:
        raise ValueError("command 必须是非空字符串")
    return _sha256(command)


@dataclass(frozen=True, slots=True)
class ShellToolContext:
    """Host 注入的执行上下文；模型永远不能构造或覆盖这些字段。"""

    run_id: str
    attempt_id: str
    tool_call_id: str
    scope: RuntimeScope
    snapshot: ExecutionSnapshot
    invocation_id: str | None = None
    main_thread_id: str | None = None

    def __post_init__(self) -> None:
        for field in ("run_id", "attempt_id", "tool_call_id"):
            object.__setattr__(self, field, _required_id(getattr(self, field), field))
        if not isinstance(self.scope, RuntimeScope):
            raise TypeError("ShellToolContext.scope 必须是 RuntimeScope")
        if not isinstance(self.snapshot, ExecutionSnapshot):
            raise TypeError("ShellToolContext.snapshot 必须是 ExecutionSnapshot")
        if self.snapshot.scope != self.scope:
            raise ShellApprovalError("shell_context_invalid", "ShellToolContext 的 Snapshot 与 Scope 不一致")
        if self.snapshot.scope.policy != self.scope.policy:
            raise ShellApprovalError("shell_context_invalid", "ShellToolContext 的 Snapshot 策略已变化")


@dataclass(frozen=True, slots=True)
class ShellToolRequest:
    """已收窄的模型请求；不含 env、roots、policy、snapshot 或 hash。"""

    command: str
    description: str
    workdir: str
    timeout_ms: int
    escalation: Escalation | None = None
    justification: str | None = None

    @property
    def requires_approval(self) -> bool:
        return self.escalation is not None

    @classmethod
    def from_model_arguments(cls, arguments: Mapping[str, Any], context: ShellToolContext) -> ShellToolRequest:
        if not isinstance(arguments, Mapping):
            raise ShellApprovalError("shell_input_invalid", "Shell 工具参数必须是 object")
        unknown = sorted(str(key) for key in arguments if key not in _MODEL_FIELDS)
        if unknown:
            raise ShellApprovalError(
                "shell_input_unknown_field",
                "Shell 工具不接受 Host 上下文字段: " + ", ".join(unknown),
            )

        command = _required_text(arguments.get("command"), "command", max_chars=MAX_COMMAND_CHARS)
        description = _required_text(
            arguments.get("description"),
            "description",
            max_chars=MAX_DESCRIPTION_CHARS,
            single_line=True,
        )
        working_root = context.scope.working_root
        raw_workdir = arguments.get("workdir", ".")
        if not isinstance(raw_workdir, str) or not raw_workdir.strip():
            raise ShellApprovalError("shell_workdir_invalid", "workdir 必须是非空相对路径")
        if "\x00" in raw_workdir or "\\" in raw_workdir or re.match(r"^[A-Za-z]:", raw_workdir):
            raise ShellApprovalError("shell_workdir_invalid", "workdir 必须是可移植的相对路径")
        relative = Path(raw_workdir)
        if relative.is_absolute() or ".." in relative.parts:
            raise ShellApprovalError("shell_workdir_invalid", "workdir 不能是绝对路径或包含 '..'")
        candidate = working_root / relative
        if candidate != working_root and not candidate.is_relative_to(working_root):
            raise ShellApprovalError("shell_workdir_invalid", "workdir 必须位于 RuntimeScope.working_root 内")
        normalized_workdir = candidate.as_posix()

        limit_ms = 300_000
        if context.scope.policy.limits.wall_seconds is not None:
            limit_ms = max(1, int(context.scope.policy.limits.wall_seconds * 1000))
        raw_timeout = arguments.get("timeout_ms", limit_ms)
        if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, int) or raw_timeout < 1:
            raise ShellApprovalError("shell_timeout_invalid", "timeout_ms 必须是正整数")
        if raw_timeout > limit_ms:
            raise ShellApprovalError("shell_timeout_exceeds_policy", "timeout_ms 超过 ExecutionSnapshot 策略上限")

        raw_permission = arguments.get("sandbox_permissions")
        raw_justification = arguments.get("justification")
        if raw_permission is None:
            if raw_justification is not None:
                raise ShellApprovalError(
                    "shell_justification_without_escalation",
                    "justification 只能与 sandbox_permissions 同时出现",
                )
            return cls(
                command=command,
                description=description,
                workdir=normalized_workdir,
                timeout_ms=raw_timeout,
            )

        if not isinstance(raw_permission, str) or not raw_permission.strip():
            raise ShellApprovalError("shell_input_invalid", "sandbox_permissions 必须是非空字符串")
        permission = raw_permission.strip().lower()
        if permission in _FORBIDDEN_ESCALATIONS:
            raise ShellApprovalError("shell_escalation_forbidden", "network 与 danger_full_access 不可升级")
        if permission not in _ALLOWED_ESCALATIONS:
            raise ShellApprovalError("shell_escalation_forbidden", "未知的 sandbox_permissions")
        if not isinstance(raw_justification, str) or not raw_justification.strip():
            raise ShellApprovalError("shell_justification_required", "sandbox_permissions 必须同时提供 justification")
        justification = _required_text(
            raw_justification,
            "justification",
            max_chars=MAX_JUSTIFICATION_CHARS,
            single_line=True,
        )
        base_mode = context.scope.policy.mode
        if permission == "workspace_write" and base_mode != "read_only":
            raise ShellApprovalError("shell_escalation_not_wider", "standing sandbox 已允许 workspace_write")
        if permission == "git_write" and base_mode != "workspace_write":
            raise ShellApprovalError("shell_escalation_not_wider", "git_write 需要 workspace_write 基础策略")
        return cls(
            command=command,
            description=description,
            workdir=normalized_workdir,
            timeout_ms=raw_timeout,
            escalation=permission,
            justification=justification,
        )

    def effective_policy(self, context: ShellToolContext) -> SandboxPolicy:
        """按审批语义派生单次有效策略；不会改变 Snapshot 或形成 session 授权。"""
        base = context.scope.policy
        if self.escalation is None:
            return base
        if self.escalation == "workspace_write":
            if base.mode != "read_only":
                raise ShellApprovalError("shell_escalation_not_wider", "workspace_write 不是升级")
            return replace(
                base,
                mode="workspace_write",
                readable_roots=tuple(dict.fromkeys((*base.readable_roots, context.scope.working_root))),
                writable_roots=(context.scope.working_root,),
            )
        if base.mode != "workspace_write":
            raise ShellApprovalError("shell_escalation_not_wider", "git_write 需要 workspace_write 基础策略")
        git_root = context.scope.working_root / ".git"
        return replace(
            base,
            writable_roots=tuple(dict.fromkeys((*base.writable_roots, git_root))),
        )

    def approval_payload(self, context: ShellToolContext, *, expires_at: datetime) -> dict[str, Any]:
        if not self.requires_approval:
            raise ShellApprovalError("shell_approval_not_required", "standing sandbox 命令不需要升级审批")
        policy = self.effective_policy(context)
        if policy.mode == "danger_full_access" or policy.network != "disabled":
            raise ShellApprovalError("shell_escalation_forbidden", "network 与 danger_full_access 不可升级")
        if context.snapshot.toolchain is not None:
            try:
                context.snapshot.toolchain.verify_integrity()
            except ToolchainUnavailable as exc:
                raise ShellApprovalError("shell_toolchain_changed", "ToolchainGrant 已变化") from exc
        return {
            "version": 1,
            "tool": SHELL_TOOL_NAME,
            "command_display": _display(self.command, truncate=False),
            "command_sha256": _sha256(self.command),
            "description": _display(self.description),
            "justification": _display(self.justification or ""),
            "cwd": self.workdir,
            "scope_kind": context.scope.kind,
            "scope_id": context.scope.id,
            "execution_snapshot_id": context.snapshot.execution_snapshot_id,
            "standing_policy_hash": context.snapshot.policy_hash,
            "policy_hash": policy_hash(policy),
            "network": policy.network,
            "env_names": sorted(policy.env_allowlist),
            "readable_roots": [root.as_posix() for root in policy.readable_roots],
            "writable_roots": [root.as_posix() for root in policy.writable_roots],
            "toolchain_grant_hash": context.snapshot.toolchain_manifest_hash,
            "timeout_ms": self.timeout_ms,
            "sandbox_permissions": self.escalation,
            "run_id": context.run_id,
            "attempt_id": context.attempt_id,
            "tool_call_id": context.tool_call_id,
            "expires_at": _iso(expires_at),
        }


@dataclass(frozen=True, slots=True)
class ShellApprovalRequest:
    """待持久化的精确审批；payload 保留完整脱敏命令，action_hash 绑定全部上下文。"""

    payload: Mapping[str, Any]
    action_hash: str
    expires_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.payload, Mapping):
            raise TypeError("ShellApprovalRequest.payload 必须是 mapping")
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))
        if not isinstance(self.action_hash, str) or not _SHA256.fullmatch(self.action_hash):
            raise ValueError("ShellApprovalRequest.action_hash 必须是 64 位小写 sha256")
        object.__setattr__(self, "expires_at", _aware(self.expires_at, "expires_at"))

    @classmethod
    def create(
        cls,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        now: datetime | None = None,
        ttl: timedelta = SHELL_APPROVAL_TTL,
    ) -> ShellApprovalRequest:
        created = _aware(now or datetime.now(UTC), "now")
        if not isinstance(ttl, timedelta) or ttl <= timedelta(0):
            raise ValueError("ttl 必须是正 timedelta")
        expires_at = created + ttl
        payload = request.approval_payload(context, expires_at=expires_at)
        return cls(payload=payload, action_hash=shell_action_hash(payload), expires_at=expires_at)

    @property
    def approval_id(self) -> str:
        return "shell-" + self.action_hash[:24]


def verify_approval_context(
    payload: Mapping[str, Any],
    action_hash: str,
    request: ShellToolRequest | None,
    context: ShellToolContext,
    *,
    now: datetime | None = None,
) -> None:
    """claim 与 spawn 前共用的复核；任何上下文或 TTL 变化都失败关闭。"""
    if not isinstance(payload, Mapping):
        raise ShellApprovalError("shell_approval_payload_invalid", "审批载荷必须是 object")
    stored_payload = dict(payload)
    if shell_action_hash(stored_payload) != action_hash:
        raise ShellApprovalError("shell_approval_hash_mismatch", "审批动作快照已被篡改")
    expires_at = _parse_iso(stored_payload.get("expires_at"))
    if _aware(now or datetime.now(UTC), "now") >= expires_at:
        raise ShellApprovalError("shell_approval_expired", "审批已过期")
    if request is not None:
        if not request.requires_approval:
            raise ShellApprovalError("shell_approval_not_required", "standing sandbox 命令不需要升级审批")
        expected = request.approval_payload(context, expires_at=expires_at)
        if expected != stored_payload:
            raise ShellApprovalError("shell_approval_context_changed", "命令、策略、快照或执行上下文已变化")
        return
    context_fields = {
        "run_id": context.run_id,
        "attempt_id": context.attempt_id,
        "tool_call_id": context.tool_call_id,
        "scope_kind": context.scope.kind,
        "scope_id": context.scope.id,
        "execution_snapshot_id": context.snapshot.execution_snapshot_id,
        "standing_policy_hash": context.snapshot.policy_hash,
        "toolchain_grant_hash": context.snapshot.toolchain_manifest_hash,
    }
    if any(stored_payload.get(name) != value for name, value in context_fields.items()):
        raise ShellApprovalError("shell_approval_context_changed", "命令、策略、快照或执行上下文已变化")
