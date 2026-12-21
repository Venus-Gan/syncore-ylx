"""一次性 Shell 升级审批的持久化与 claim/spawn 前复核。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import desc, inspect, select
from sqlalchemy.orm import Session

from db_models import ShellApprovalRecord
from domain.execution import ExecutionRequest, ExecutionSnapshot
from domain.shell import (
    ShellApprovalError,
    ShellApprovalRequest,
    ShellToolContext,
    ShellToolRequest,
    shell_action_hash,
    shell_command_sha256,
    verify_approval_context,
)

_ACTIVE_STATUSES = ("pending", "claimed")


def _now(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("审批时钟必须带时区")
    return value.astimezone(UTC)


def _public(record: ShellApprovalRecord) -> dict:
    return {
        "approval_id": record.id,
        "run_id": record.run_id,
        "attempt_id": record.attempt_id,
        "tool_call_id": record.tool_call_id,
        "status": record.status,
        "action_hash": record.action_hash,
        "payload": dict(record.action_payload or {}),
        "expires_at": record.expires_at,
        "claimed_at": record.claimed_at,
        "consumed_at": record.consumed_at,
        "error_code": record.error_code,
    }


class ShellApprovalRepository:
    """只允许一次 claim 与一次 spawn 消费；所有比较在同一事务内完成。"""

    @staticmethod
    def public(record) -> dict:
        return _public(record)

    def create(
        self,
        session: Session,
        approval: ShellApprovalRequest,
        context: ShellToolContext,
        *,
        conversation_id: str,
        now: datetime | None = None,
    ) -> dict:
        created = _now(now)
        existing = session.scalar(
            select(ShellApprovalRecord).where(
                ShellApprovalRecord.run_id == context.run_id,
                ShellApprovalRecord.attempt_id == context.attempt_id,
                ShellApprovalRecord.tool_call_id == context.tool_call_id,
            )
        )
        if existing is not None:
            raise ShellApprovalError("shell_approval_already_exists", "该 Attempt 的 tool_call 已有 Shell 审批")
        record = ShellApprovalRecord(
            run_id=context.run_id,
            attempt_id=context.attempt_id,
            conversation_id=conversation_id,
            tool_call_id=context.tool_call_id,
            status="pending",
            action_hash=approval.action_hash,
            action_payload=dict(approval.payload),
            expires_at=approval.expires_at.isoformat(),
            created_at=created.isoformat(),
            updated_at=created.isoformat(),
        )
        session.add(record)
        session.flush()
        return _public(record)

    def get(
        self,
        session: Session,
        run_id: str,
        tool_call_id: str,
        *,
        attempt_id: str | None = None,
    ) -> ShellApprovalRecord | None:
        """按 Attempt 身份取审批；观测路径可只按 Run+call 取最近一条。

        Retry 后同一 tool_call_id 可能在多个 Attempt 各有审批，授权、领取与消费
        必须给出 attempt_id，不能靠 Run 级唯一性隐式选中旧行。
        """
        query = select(ShellApprovalRecord).where(
            ShellApprovalRecord.run_id == run_id,
            ShellApprovalRecord.tool_call_id == tool_call_id,
        )
        if attempt_id is not None:
            return session.scalar(query.where(ShellApprovalRecord.attempt_id == attempt_id))
        return session.scalar(query.order_by(desc(ShellApprovalRecord.created_at)).limit(1))

    def latest(self, session: Session, run_id: str) -> ShellApprovalRecord | None:
        return session.scalar(
            select(ShellApprovalRecord)
            .where(ShellApprovalRecord.run_id == run_id)
            .order_by(desc(ShellApprovalRecord.created_at))
        )

    def claim(
        self,
        session: Session,
        request: ShellToolRequest | None,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
        now: datetime | None = None,
    ) -> dict | None:
        current = _now(now)
        record = self.get(session, context.run_id, context.tool_call_id, attempt_id=context.attempt_id)
        if record is None:
            raise ShellApprovalError("shell_approval_not_found", "没有待处理的 Shell 审批")
        if record.status != "pending":
            if record.status == "expired":
                raise ShellApprovalError("shell_approval_expired", "审批已过期")
            raise ShellApprovalError("shell_approval_consumed", "审批已被领取或消费")
        self._verify_stored(record)
        if expected_action_hash and expected_action_hash != record.action_hash:
            raise ShellApprovalError("shell_approval_hash_mismatch", "审批动作摘要不匹配")
        expires_at = self._expiry(record)
        if current >= expires_at:
            self._mark_expired(session, record, current)
            return None
        try:
            verify_approval_context(
                record.action_payload or {},
                record.action_hash,
                request,
                context,
                now=current,
            )
        except ShellApprovalError:
            raise
        result = session.execute(
            ShellApprovalRecord.__table__.update()
            .where(
                ShellApprovalRecord.id == record.id,
                ShellApprovalRecord.status == "pending",
            )
            .values(status="claimed", claimed_at=current.isoformat(), updated_at=current.isoformat())
        )
        if result.rowcount != 1:
            raise ShellApprovalError("shell_approval_consumed", "审批已被领取")
        session.expire(record)
        session.refresh(record)
        return _public(record)

    def consume_for_spawn(
        self,
        session: Session,
        request: ShellToolRequest | None,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
        now: datetime | None = None,
    ) -> dict | None:
        current = _now(now)
        record = self.get(session, context.run_id, context.tool_call_id, attempt_id=context.attempt_id)
        if record is None:
            raise ShellApprovalError("shell_approval_not_found", "没有待处理的 Shell 审批")
        if record.status == "consumed":
            raise ShellApprovalError("shell_approval_consumed", "审批已被消费")
        if record.status == "expired":
            raise ShellApprovalError("shell_approval_expired", "审批已过期")
        if record.status != "claimed":
            raise ShellApprovalError("shell_approval_not_claimed", "审批尚未领取")
        self._verify_stored(record)
        if expected_action_hash and expected_action_hash != record.action_hash:
            raise ShellApprovalError("shell_approval_hash_mismatch", "审批动作摘要不匹配")
        if current >= self._expiry(record):
            self._mark_expired(session, record, current)
            return None
        verify_approval_context(
            record.action_payload or {},
            record.action_hash,
            request,
            context,
            now=current,
        )
        result = session.execute(
            ShellApprovalRecord.__table__.update()
            .where(
                ShellApprovalRecord.id == record.id,
                ShellApprovalRecord.status == "claimed",
            )
            .values(status="consumed", consumed_at=current.isoformat(), updated_at=current.isoformat())
        )
        if result.rowcount != 1:
            raise ShellApprovalError("shell_approval_consumed", "审批已被消费")
        session.expire(record)
        session.refresh(record)
        return _public(record)

    def reject(
        self,
        session: Session,
        request: ShellToolRequest | None,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
    ) -> dict:
        """拒绝与批准使用同一精确 request/context/action_hash 复核。"""
        current = _now(None)
        record = self.get(session, context.run_id, context.tool_call_id, attempt_id=context.attempt_id)
        if record is None:
            raise ShellApprovalError("shell_approval_not_found", "没有待处理审批")
        if record.status not in _ACTIVE_STATUSES:
            raise ShellApprovalError("shell_approval_unavailable", "审批已消费或不可取消")
        self._verify_stored(record)
        if expected_action_hash and expected_action_hash != record.action_hash:
            raise ShellApprovalError("shell_approval_hash_mismatch", "审批动作摘要不匹配")
        verify_approval_context(
            record.action_payload or {},
            record.action_hash,
            request,
            context,
            now=current,
        )
        result = session.execute(
            ShellApprovalRecord.__table__.update()
            .where(
                ShellApprovalRecord.id == record.id,
                ShellApprovalRecord.status.in_(_ACTIVE_STATUSES),
            )
            .values(
                status="cancelled",
                resolved_at=current.isoformat(),
                updated_at=current.isoformat(),
                error_code="approval_rejected",
            )
        )
        if result.rowcount != 1:
            raise ShellApprovalError("shell_approval_unavailable", "审批已被消费")
        session.expire(record)
        session.refresh(record)
        return _public(record)

    def pending_for_run(self, session: Session, run_id: str):
        return session.scalar(
            select(ShellApprovalRecord)
            .where(
                ShellApprovalRecord.run_id == run_id,
                ShellApprovalRecord.status == "pending",
            )
            .order_by(ShellApprovalRecord.created_at.desc())
            .limit(1)
        )

    def cancel_one(self, session: Session, run_id: str, tool_call_id: str, *, attempt_id: str | None = None) -> int:
        current = datetime.now(UTC).isoformat()
        conditions = [
            ShellApprovalRecord.run_id == run_id,
            ShellApprovalRecord.tool_call_id == tool_call_id,
            ShellApprovalRecord.status.in_(_ACTIVE_STATUSES),
        ]
        if attempt_id is not None:
            conditions.append(ShellApprovalRecord.attempt_id == attempt_id)
        result = session.execute(
            ShellApprovalRecord.__table__.update()
            .where(*conditions)
            .values(status="cancelled", resolved_at=current, updated_at=current, error_code="approval_rejected")
        )
        return int(result.rowcount or 0)

    def cancel_all_active(self, session: Session) -> None:
        """启动回收也覆盖终态已提交但清理尚未执行的旧 Run。"""
        if inspect(session.get_bind()).has_table("shell_approvals"):
            self._cancel_active(session)

    def cancel(self, session: Session, run_id: str) -> int:
        return self._cancel_active(session, ShellApprovalRecord.run_id == run_id)

    def _cancel_active(self, session: Session, *conditions) -> int:
        current = datetime.now(UTC).isoformat()
        statement = ShellApprovalRecord.__table__.update().where(
            ShellApprovalRecord.status.in_(_ACTIVE_STATUSES), *conditions
        )
        result = session.execute(
            statement.values(status="cancelled", resolved_at=current, updated_at=current, error_code="run_cancelled")
        )
        return int(result.rowcount or 0)

    def authorizes_execution(
        self,
        session: Session,
        request: ExecutionRequest,
        snapshot: ExecutionSnapshot,
        *,
        require_unexpired: bool,
    ) -> bool:
        """允许且仅允许已消费的精确审批把有效策略带入同一次执行。"""
        record = self.get(session, request.run_id, request.tool_call_id, attempt_id=request.attempt_id)
        if record is None or record.status != "consumed":
            return False
        try:
            self._verify_stored(record)
        except ShellApprovalError:
            return False
        if require_unexpired and _now(None) >= self._expiry(record):
            return False
        payload = record.action_payload or {}
        if not isinstance(request.command, str):
            return False
        timeout_ms = int(round(request.timeout_seconds * 1000)) if request.timeout_seconds is not None else None
        return (
            payload.get("command_sha256") == shell_command_sha256(request.command)
            and isinstance(payload.get("cwd"), str)
            and Path(payload["cwd"]).resolve(strict=False) == Path(request.cwd)
            and payload.get("scope_kind") == request.scope.kind
            and payload.get("scope_id") == request.scope.id
            and payload.get("execution_snapshot_id") == request.execution_snapshot_id
            and payload.get("standing_policy_hash") == snapshot.policy_hash
            and payload.get("policy_hash") == request.policy_hash
            and payload.get("network") == request.policy.network
            and payload.get("env_names") == sorted(request.policy.env_allowlist)
            and payload.get("readable_roots") == [root.as_posix() for root in request.policy.readable_roots]
            and payload.get("writable_roots") == [root.as_posix() for root in request.policy.writable_roots]
            and payload.get("toolchain_grant_hash") == snapshot.toolchain_manifest_hash
            and payload.get("timeout_ms") == timeout_ms
            and payload.get("run_id") == request.run_id
            and payload.get("attempt_id") == request.attempt_id
            and payload.get("tool_call_id") == request.tool_call_id
        )

    @staticmethod
    def _verify_stored(record: ShellApprovalRecord) -> None:
        payload = record.action_payload if isinstance(record.action_payload, dict) else {}
        # expires_at 列与 payload 是同一事实的两份持久化；即使 hash 被同步重算，
        # 两者不一致也不能成为可领取审批。
        if payload.get("expires_at") != record.expires_at:
            raise ShellApprovalError("shell_approval_expiry_mismatch", "审批有效期列与动作快照不一致")
        if shell_action_hash(payload) != record.action_hash:
            raise ShellApprovalError("shell_approval_hash_mismatch", "审批动作快照已被篡改")

    @staticmethod
    def _expiry(record: ShellApprovalRecord) -> datetime:
        try:
            value = datetime.fromisoformat(record.expires_at)
        except (TypeError, ValueError) as exc:
            raise ShellApprovalError("shell_approval_payload_invalid", "审批有效期无效") from exc
        if value.tzinfo is None or value.utcoffset() is None:
            raise ShellApprovalError("shell_approval_payload_invalid", "审批有效期缺少时区")
        return value.astimezone(UTC)

    @staticmethod
    def _mark_expired(session: Session, record: ShellApprovalRecord, now: datetime) -> None:
        session.execute(
            ShellApprovalRecord.__table__.update()
            .where(
                ShellApprovalRecord.id == record.id,
                ShellApprovalRecord.status.in_(_ACTIVE_STATUSES),
            )
            .values(
                status="expired",
                resolved_at=now.isoformat(),
                updated_at=now.isoformat(),
                error_code="shell_approval_expired",
            )
        )
