"""一次性 Shell 升级审批的持久化与 claim/spawn 前复核。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from db_models import ShellApprovalRecord
from domain.shell import (
    ShellApprovalError,
    ShellApprovalRequest,
    ShellToolContext,
    ShellToolRequest,
    shell_action_hash,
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
                ShellApprovalRecord.tool_call_id == context.tool_call_id,
            )
        )
        if existing is not None:
            raise ShellApprovalError("shell_approval_already_exists", "该 tool_call 已有 Shell 审批")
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

    def get(self, session: Session, run_id: str, tool_call_id: str) -> ShellApprovalRecord | None:
        return session.scalar(
            select(ShellApprovalRecord).where(
                ShellApprovalRecord.run_id == run_id,
                ShellApprovalRecord.tool_call_id == tool_call_id,
            )
        )

    def latest(self, session: Session, run_id: str) -> ShellApprovalRecord | None:
        return session.scalar(
            select(ShellApprovalRecord)
            .where(ShellApprovalRecord.run_id == run_id)
            .order_by(desc(ShellApprovalRecord.created_at))
        )

    def claim(
        self,
        session: Session,
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
        now: datetime | None = None,
    ) -> dict | None:
        current = _now(now)
        record = self.get(session, context.run_id, context.tool_call_id)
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
        request: ShellToolRequest,
        context: ShellToolContext,
        *,
        expected_action_hash: str | None = None,
        now: datetime | None = None,
    ) -> dict | None:
        current = _now(now)
        record = self.get(session, context.run_id, context.tool_call_id)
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

    def cancel(self, session: Session, run_id: str) -> int:
        current = datetime.now(UTC).isoformat()
        result = session.execute(
            ShellApprovalRecord.__table__.update()
            .where(
                ShellApprovalRecord.run_id == run_id,
                ShellApprovalRecord.status.in_(_ACTIVE_STATUSES),
            )
            .values(status="cancelled", resolved_at=current, updated_at=current, error_code="run_cancelled")
        )
        return int(result.rowcount or 0)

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
