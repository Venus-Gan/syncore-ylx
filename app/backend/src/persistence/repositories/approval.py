from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import desc, inspect, select, update
from sqlalchemy.orm import Session, undefer

from approval_actions import approval_expiry, hash_action, normalize_hitl_event, public_approval
from db_models import ApprovalRecord, RunAttemptRecord, RunRecord, iso_now
from domain.run_attempts import Checkpoint, ClaimedResume
from errors import ConflictError, WorkbenchError


class ApprovalRepository:
    """Approval 聚合的持久化与一次性领取语义；事务由调用方持有。"""

    @staticmethod
    def action_hash(
        run_id: str,
        interrupt_id: str,
        action_payload: dict,
        config_hash: str,
        runtime_revision: int,
    ) -> str:
        return hash_action(run_id, interrupt_id, action_payload, config_hash, runtime_revision)

    @staticmethod
    def public_payload(record: ApprovalRecord) -> dict:
        return public_approval(record)

    def create_pending(self, session: Session, run: RunRecord, event: dict, attempt_id: str | None = None) -> dict:
        """写入 pending Approval 并把 Run 原子地置为等待审批。"""
        normalized = normalize_hitl_event(event, fallback_id=run.id)
        interrupt_id = normalized["approval_id"]
        action_payload = normalized["action_payload"]
        action = normalized["tool_name"]
        title = normalized["title"]
        description = normalized["description"]
        now = iso_now()
        current = session.get(RunRecord, run.id)
        if current is None:
            raise WorkbenchError("run_not_found", "Run 不存在", 404)
        existing = session.scalar(
            select(ApprovalRecord).where(
                ApprovalRecord.run_id == run.id,
                ApprovalRecord.interrupt_id == interrupt_id,
            )
        )
        if existing is not None:
            if not attempt_id or not existing.attempt_id or existing.attempt_id == attempt_id:
                raise WorkbenchError("approval_already_exists", "该中断已有审批记录")
            # Retry 可能从运行时收到相同的工具 ID。文件调用仍按原 ID 记账，审批必须换新。
            interrupt_id = uuid4().hex
        action_hash = self.action_hash(
            run.id,
            interrupt_id,
            action_payload,
            run.config_hash,
            run.runtime_revision,
        )
        if current.status not in ("pending", "running"):
            raise ConflictError(
                "run_status_conflict",
                f"Run 状态不能从 {current.status} 迁移到 waiting_for_approval",
            )
        record = ApprovalRecord(
            run_id=run.id,
            attempt_id=attempt_id,
            conversation_id=run.conversation_id,
            interrupt_id=interrupt_id,
            kind=normalized["kind"],
            decision_kind=normalized["kind"],
            status="pending",
            title=title,
            description=description,
            action=action,
            action_hash=action_hash,
            action_payload=action_payload,
            risk=normalized["risk"],
            runtime_revision=run.runtime_revision,
            allowed_decisions=normalized["allowed_decisions"],
            config_hash=run.config_hash,
            expires_at=approval_expiry(),
            created_at=now,
            updated_at=now,
        )
        if isinstance(event.get("checkpoint"), Checkpoint):
            record.checkpoint = {"position": asdict(event["checkpoint"])}
        session.add(record)
        current.status = "waiting_for_approval"
        current.updated_at = now
        session.flush()
        return self.public_payload(record)

    def reissue(self, session: Session, run: RunRecord, attempt_id: str, parent: ApprovalRecord) -> ApprovalRecord:
        """重新绑定动作和有效期，不复制响应、领取状态或旧中断 ID。"""
        interrupt_id = uuid4().hex
        record = ApprovalRecord(
            run_id=run.id,
            attempt_id=attempt_id,
            conversation_id=run.conversation_id,
            interrupt_id=interrupt_id,
            kind=parent.kind,
            decision_kind=parent.decision_kind,
            status="pending",
            title=parent.title,
            description=parent.description,
            action=parent.action,
            action_hash=hash_action(run.id, interrupt_id, parent.action_payload, run.config_hash, run.runtime_revision),
            action_payload=parent.action_payload,
            risk=parent.risk,
            runtime_revision=run.runtime_revision,
            allowed_decisions=parent.allowed_decisions,
            config_hash=run.config_hash,
            expires_at=approval_expiry(),
            checkpoint={"position": parent.checkpoint["position"], "source": parent.id},
        )
        session.add(record)
        run.status = "waiting_for_approval"
        session.flush()
        return record

    def claim(
        self,
        session: Session,
        run_id: str,
        decision: str,
        *,
        answer: str | None = None,
        expected_action_hash: str | None = None,
        expected_interrupt_id: str | None = None,
    ) -> str | None:
        """一次性领取 pending Approval；哈希、配置、修订、过期任一不符即拒绝。"""
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat()
        run = session.get(RunRecord, run_id)
        if run is None:
            raise WorkbenchError("run_not_found", "Run 不存在", 404)
        record = session.scalar(
            select(ApprovalRecord)
            .where(ApprovalRecord.run_id == run_id, ApprovalRecord.status == "pending")
            .order_by(desc(ApprovalRecord.created_at))
        )
        if run.status != "waiting_for_approval" or record is None:
            raise WorkbenchError("approval_not_pending", "Run 当前没有待处理审批")
        if expected_interrupt_id is None and expected_action_hash is None:
            # 旧客户端只可省略首个 Attempt 的首次目标，后续响应无法证明对应哪一轮。
            later_attempt = session.scalar(
                select(RunAttemptRecord.id)
                .where(RunAttemptRecord.run_id == run_id, RunAttemptRecord.attempt_no > 1)
                .limit(1)
            )
            other = session.scalar(
                select(ApprovalRecord.id)
                .where(ApprovalRecord.run_id == run_id, ApprovalRecord.id != record.id)
                .limit(1)
            )
            if later_attempt is not None or other is not None:
                raise WorkbenchError("approval_target_mismatch", "请指定当前审批中断或动作摘要")
        if expected_interrupt_id is not None and expected_interrupt_id != record.interrupt_id:
            raise WorkbenchError("approval_target_mismatch", "审批中断与当前请求不一致")
        if record.config_hash != run.config_hash:
            raise WorkbenchError("approval_config_changed", "Run 配置已变化，审批不能恢复")
        if int(record.runtime_revision or 1) != int(run.runtime_revision or 1):
            raise WorkbenchError("approval_revision_changed", "Run 版本已变化，审批不能恢复")
        stored_hash = self.action_hash(
            run.id,
            record.interrupt_id,
            record.action_payload or {},
            record.config_hash,
            record.runtime_revision,
        )
        if stored_hash != record.action_hash:
            raise WorkbenchError("approval_hash_mismatch", "审批动作快照已被篡改")
        if expected_action_hash is not None and expected_action_hash != record.action_hash:
            raise WorkbenchError("approval_hash_mismatch", "审批动作摘要不匹配")
        if record.expires_at and datetime.fromisoformat(record.expires_at) <= now_dt:
            session.execute(
                update(ApprovalRecord)
                .where(ApprovalRecord.id == record.id, ApprovalRecord.status == "pending")
                .values(
                    status="expired",
                    resolved_at=now,
                    updated_at=now,
                    error_code="approval_expired",
                )
                .execution_options(synchronize_session=False)
            )
            # 过期状态由本事务提交；异常必须在提交后由 facade 抛出，避免回滚过期标记。
            return None
        self._claim_record(session, record, decision, answer, now)
        return record.interrupt_id

    @staticmethod
    def _query(session: Session):
        query = select(ApprovalRecord)
        columns = {column["name"] for column in inspect(session.get_bind()).get_columns("approvals")}
        return query.options(undefer(ApprovalRecord.attempt_id)) if "attempt_id" in columns else query

    def for_interrupt(self, session: Session, run_id: str, interrupt_id: str) -> ApprovalRecord | None:
        return session.scalar(
            self._query(session).where(
                ApprovalRecord.run_id == run_id,
                ApprovalRecord.interrupt_id == interrupt_id,
            )
        )

    def pending(self, session: Session, run_id: str) -> ApprovalRecord | None:
        return session.scalar(
            self._query(session)
            .where(ApprovalRecord.run_id == run_id, ApprovalRecord.status == "pending")
            .order_by(desc(ApprovalRecord.created_at))
        )

    def latest_pending_kind(self, session: Session, conversation_id: str) -> str | None:
        return session.scalar(
            select(ApprovalRecord.kind)
            .where(
                ApprovalRecord.conversation_id == conversation_id,
                ApprovalRecord.status == "pending",
            )
            .order_by(desc(ApprovalRecord.created_at))
            .limit(1)
        )

    def claimed_resume(self, session: Session, run_id: str, interrupt_id: str | None = None) -> ClaimedResume:
        """只恢复本次领取的审批，不能取到另一轮的响应。"""
        query = select(ApprovalRecord).where(ApprovalRecord.run_id == run_id, ApprovalRecord.status == "responding")
        if interrupt_id is not None:
            query = query.where(ApprovalRecord.interrupt_id == interrupt_id)
        record = session.scalar(query.order_by(desc(ApprovalRecord.updated_at)))
        if record is None or not isinstance(record.response, dict):
            raise WorkbenchError("approval_not_pending", "Run 当前没有已领取审批")
        payload = record.action_payload or {}
        count = payload.get("action_request_count")
        legacy = payload.get("action_requests")
        if not isinstance(count, int):
            count = len(legacy) if isinstance(legacy, list) else 1
        if not record.attempt_id:
            raise ConflictError("execution_identity_stale", "审批缺少 Attempt 身份")
        return ClaimedResume(
            attempt_id=record.attempt_id,
            interrupt_id=record.interrupt_id,
            decision=str(record.response.get("decision") or "reject"),
            action_requests=max(1, count),
            checkpoint=Checkpoint(**record.checkpoint["position"])
            if record.checkpoint and "source" in record.checkpoint
            else None,
        )

    def resolve(self, session: Session, run_id: str, success: bool) -> None:
        now = iso_now()
        session.execute(
            update(ApprovalRecord)
            .where(ApprovalRecord.run_id == run_id, ApprovalRecord.status == "responding")
            .values(
                status="resolved" if success else "failed",
                resolved_at=now,
                updated_at=now,
                error_code=None if success else "run_failed",
            )
            .execution_options(synchronize_session=False)
        )

    def cancel_pending(self, session: Session, run_id: str) -> None:
        now = iso_now()
        session.execute(
            update(ApprovalRecord)
            .where(
                ApprovalRecord.run_id == run_id,
                ApprovalRecord.status.in_(("pending", "responding")),
            )
            .values(status="cancelled", resolved_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )

    def cancel_all_active(self, session: Session) -> None:
        now = iso_now()
        session.execute(
            update(ApprovalRecord)
            .where(ApprovalRecord.status.in_(("pending", "responding")))
            .values(status="cancelled", resolved_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )

    def _claim_record(
        self,
        session: Session,
        record: ApprovalRecord,
        decision: str,
        answer: str | None,
        now: str,
    ) -> None:
        if decision not in (record.allowed_decisions or []):
            raise WorkbenchError("approval_decision_invalid", "审批决策不在允许范围内")
        response = {"decision": decision, "claimed_at": now}
        if decision == "respond":
            if not isinstance(answer, str) or not answer.strip():
                raise WorkbenchError("approval_answer_invalid", "回答不能为空")
            response["answer_chars"] = len(answer)
        result = session.execute(
            update(ApprovalRecord)
            .where(ApprovalRecord.id == record.id, ApprovalRecord.status == "pending")
            .values(status="responding", response=response, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise WorkbenchError("approval_consumed", "审批已被领取")
