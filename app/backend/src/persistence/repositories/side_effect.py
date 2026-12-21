"""逐调用副作用账本的持久化：受理、放行、真实结果与人工对账。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from db_models import AgentInvocationRecord, SideEffectRecord, iso_now
from domain.side_effect import (
    TERMINAL_SIDE_EFFECT_STATUSES,
    ReplayConfirmation,
    SideEffectError,
    SideEffectResult,
    SideEffectSettlement,
    assert_side_effect_transition,
    checked_settlement_result,
    checked_side_effect_status,
    merge_evidence,
)

OPEN_STATUSES = ("accepted", "started")


def _now(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("副作用账本时钟必须带时区")
    return value.astimezone(UTC)


def _public(record: SideEffectRecord | None) -> dict | None:
    if record is None:
        return None
    return {
        "id": record.id,
        "run_id": record.run_id,
        "attempt_id": record.attempt_id,
        "invocation_id": record.invocation_id,
        "conversation_id": record.conversation_id,
        "tool_call_id": record.tool_call_id,
        "tool": record.tool,
        "action_hash": record.action_hash,
        "action_summary": record.action_summary,
        "scope_kind": record.scope_kind,
        "scope_id": record.scope_id,
        "idempotency_key": record.idempotency_key,
        "status": record.status,
        "accepted_at": record.accepted_at,
        "started_at": record.started_at,
        "ended_at": record.ended_at,
        "result_summary": dict(record.result_summary or {}),
        "config_hash": record.config_hash,
        "runtime_revision": record.runtime_revision,
        "unknown_reason": record.unknown_reason,
        "evidence_refs": list(record.evidence_refs or []),
        "settlement": dict(record.settlement) if record.settlement else None,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


class SideEffectRepository:
    """一次调用一行；状态只按真实放行与结果证据迁移，终态不可回退。"""

    def get(self, session: Session, side_effect_id: str) -> SideEffectRecord | None:
        return session.get(SideEffectRecord, side_effect_id)

    def main_invocation(self, session: Session, run_id: str, attempt_id: str, thread_id: str):
        # 主线程由实际 Attempt 和 Conversation 唯一定位，HITL 恢复沿用此身份。
        return session.scalars(
            select(AgentInvocationRecord).where(
                AgentInvocationRecord.run_id == run_id,
                AgentInvocationRecord.attempt_id == attempt_id,
                AgentInvocationRecord.invocation_thread_id == thread_id,
                AgentInvocationRecord.parent_invocation_id.is_(None),
            )
        ).one_or_none()

    def accept(
        self,
        session: Session,
        *,
        side_effect_id: str,
        run_id: str,
        attempt_id: str,
        conversation_id: str,
        tool_call_id: str,
        tool: str,
        action_hash: str,
        action_summary: str,
        scope_kind: str,
        scope_id: str,
        config_hash: str,
        runtime_revision: int,
        invocation_id: str,
        idempotency_key: str | None = None,
        evidence_ref: str | None = None,
        now: datetime | None = None,
    ) -> dict:
        created = _now(now).isoformat()
        existing = self.get(session, side_effect_id)
        if existing is not None:
            if existing.action_hash != action_hash or existing.invocation_id != invocation_id:
                raise SideEffectError("side_effect_context_changed", "同一 tool_call 的副作用动作已变化")
            if existing.status in OPEN_STATUSES:
                if evidence_ref:
                    existing.evidence_refs = merge_evidence(existing.evidence_refs, evidence_ref)
                    existing.updated_at = created
                return _public(existing)
            raise SideEffectError("side_effect_already_terminal", "该 tool_call 的副作用已结算为终态")
        record = SideEffectRecord(
            id=side_effect_id,
            run_id=run_id,
            attempt_id=attempt_id,
            invocation_id=invocation_id,
            conversation_id=conversation_id,
            tool_call_id=tool_call_id,
            tool=tool,
            action_hash=action_hash,
            action_summary=action_summary,
            scope_kind=scope_kind,
            scope_id=scope_id,
            idempotency_key=idempotency_key,
            status="accepted",
            accepted_at=created,
            config_hash=config_hash,
            runtime_revision=max(1, int(runtime_revision)),
            evidence_refs=merge_evidence(None, evidence_ref),
            created_at=created,
            updated_at=created,
        )
        session.add(record)
        session.flush()
        return _public(record)

    def start(
        self,
        session: Session,
        side_effect_id: str,
        *,
        evidence_ref: str,
        action_digest: str,
        confirmations: tuple[ReplayConfirmation, ...] = (),
        now: datetime | None = None,
    ) -> dict:
        current = _now(now).isoformat()
        record = self.get(session, side_effect_id)
        if record is None:
            raise SideEffectError("side_effect_not_found", "副作用账本行不存在")
        assert_side_effect_transition(record.status, "started")
        fingerprint = f"action_sha256:{action_digest}"
        prior = session.scalars(
            select(SideEffectRecord).where(
                SideEffectRecord.run_id == record.run_id,
                SideEffectRecord.attempt_id != record.attempt_id,
                SideEffectRecord.tool == record.tool,
                SideEffectRecord.status != "accepted",
            )
        )
        for source in prior:
            refs = source.evidence_refs or []
            if fingerprint not in refs and any(ref.startswith("action_sha256:") for ref in refs):
                continue
            # 跨 Attempt 的相同动作必须逐项核对。旧数据缺少比较依据也不能默许重放。
            if (
                fingerprint not in refs
                or not source.settlement
                or source.settlement.get("result") == "abandoned"
                or not source.idempotency_key
                or not source.idempotency_key.strip()
                or source.idempotency_key != record.idempotency_key
                or (source.scope_kind, source.scope_id, source.config_hash, source.runtime_revision)
                != (record.scope_kind, record.scope_id, record.config_hash, record.runtime_revision)
                or not any(
                    item.source_id == source.id
                    and item.target_id == record.id
                    and item.action_hash == record.action_hash
                    and item.actor.strip()
                    for item in confirmations
                )
            ):
                raise SideEffectError("side_effect_replay_forbidden", "缺少逐项对账、幂等依据或独立重放确认")
            record.evidence_refs = merge_evidence(record.evidence_refs, f"replay_of:{source.id}")
        record.evidence_refs = merge_evidence(record.evidence_refs, fingerprint)
        record.status = "started"
        record.started_at = current
        record.unknown_reason = None
        record.evidence_refs = merge_evidence(record.evidence_refs, evidence_ref)
        record.updated_at = current
        session.flush()
        return _public(record)

    def finish(
        self,
        session: Session,
        side_effect_id: str,
        *,
        status: str,
        result_summary: dict,
        unknown_reason: str | None,
        evidence_ref: str,
        now: datetime | None = None,
    ) -> dict:
        checked = checked_side_effect_status(status)
        if checked not in TERMINAL_SIDE_EFFECT_STATUSES:
            raise SideEffectError("side_effect_transition_invalid", "副作用终态只能是 completed/failed/unknown")
        current = _now(now).isoformat()
        record = self.get(session, side_effect_id)
        if record is None:
            raise SideEffectError("side_effect_not_found", "副作用账本行不存在")
        assert_side_effect_transition(record.status, checked)
        record.status = checked
        record.ended_at = current
        record.result_summary = dict(result_summary)
        record.unknown_reason = unknown_reason if checked == "unknown" else None
        record.evidence_refs = merge_evidence(record.evidence_refs, evidence_ref)
        record.updated_at = current
        session.flush()
        return _public(record)

    def supplement(self, record: SideEffectRecord, result: SideEffectResult) -> None:
        """迟到的确定结果只能补原行。首次证据不可被重复或冲突回调覆盖。"""
        late = next((ref for ref in record.evidence_refs if ref.startswith("late:")), None)
        if record.status == "unknown" and late is None and result.status in ("completed", "failed"):
            record.result_summary = {**(record.result_summary or {}), **result.summary}
            refs = merge_evidence(record.evidence_refs, result.evidence_ref)
            record.evidence_refs = merge_evidence(refs, f"late:{result.status}")
            record.updated_at = iso_now()
            return
        expected = late.removeprefix("late:") if late else record.status
        if (
            result.status != expected
            or result.evidence_ref not in record.evidence_refs
            or any((record.result_summary or {}).get(key) != value for key, value in result.summary.items())
        ):
            raise SideEffectError("side_effect_result_conflict", "调用已有不同的结果证据")

    def settle(
        self,
        session: Session,
        side_effect_id: str,
        decision: SideEffectSettlement,
        *,
        now: datetime | None = None,
    ) -> dict:
        clean_actor = decision.actor.strip()
        if not clean_actor:
            raise SideEffectError("side_effect_settlement_invalid", "对账人不能为空")
        checked_result = checked_settlement_result(decision.result)
        current = _now(now).isoformat()
        record = self.get(session, side_effect_id)
        if record is None:
            raise SideEffectError("side_effect_not_found", "副作用账本行不存在")
        if record.status != "unknown":
            raise SideEffectError("side_effect_not_unknown", "只有 unknown 副作用需要逐项对账")
        if record.settlement:
            raise SideEffectError("side_effect_already_settled", "该副作用已对账")
        settlement = {
            "actor": clean_actor,
            "result": checked_result,
            "note": decision.note,
            "settled_at": current,
            "unknown_reason": record.unknown_reason,
        }
        changed = session.execute(
            update(SideEffectRecord)
            .where(
                SideEffectRecord.id == side_effect_id,
                SideEffectRecord.status == "unknown",
                SideEffectRecord.settlement.is_(None),
            )
            .values(settlement=settlement, updated_at=current)
        )
        if changed.rowcount != 1:
            raise SideEffectError("side_effect_already_settled", "该副作用已对账")
        session.refresh(record)
        return _public(record)

    def for_run(self, session: Session, run_id: str) -> list[dict]:
        rows = session.scalars(
            select(SideEffectRecord)
            .where(SideEffectRecord.run_id == run_id)
            .order_by(SideEffectRecord.created_at, SideEffectRecord.tool_call_id)
        )
        return [_public(row) for row in rows]

    def open_unknown(self, session: Session, run_id: str, attempt_id: str, *, include_started: bool = False) -> bool:
        statuses = ("unknown", "started") if include_started else ("unknown",)
        return (
            session.scalar(
                select(SideEffectRecord.id)
                .where(
                    SideEffectRecord.run_id == run_id,
                    SideEffectRecord.attempt_id == attempt_id,
                    SideEffectRecord.status.in_(statuses),
                    SideEffectRecord.settlement.is_(None),
                )
                .limit(1)
            )
            is not None
        )

    def call_ids(self, session: Session, run_id: str, attempt_id: str) -> frozenset[str]:
        return frozenset(
            session.scalars(
                select(SideEffectRecord.tool_call_id).where(
                    SideEffectRecord.run_id == run_id,
                    SideEffectRecord.attempt_id == attempt_id,
                )
            )
        )

    def mark_open_unknown(
        self,
        session: Session,
        run_id: str,
        attempt_id: str,
        *,
        reason: str,
        evidence_ref: str | None = None,
    ) -> list[str]:
        """启动恢复只结算未知：已放行但缺少结果证据的调用转 unknown，已消费未放行保持 accepted。"""
        records = list(
            session.scalars(
                select(SideEffectRecord).where(
                    SideEffectRecord.run_id == run_id,
                    SideEffectRecord.attempt_id == attempt_id,
                    SideEffectRecord.status == "started",
                )
            )
        )
        now = iso_now()
        for record in records:
            record.status = "unknown"
            record.ended_at = now
            record.unknown_reason = reason
            record.evidence_refs = merge_evidence(record.evidence_refs, evidence_ref)
            record.updated_at = now
        session.flush()
        return [record.id for record in records]
