"""MemoryCommit 持久化：来源链校验、revision、幂等、审查与软删除。

只有 application 用例可以调用本服务；runtime 不导入本模块，也没有写
memory_commits 的执行端口。删除与撤销保留行和来源链，供备份/恢复审计。
"""

from __future__ import annotations

import hashlib

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from db_models import (
    ConversationRecord,
    ExpertRecord,
    MemoryCommitRecord,
    RunAttemptRecord,
    RunRecord,
    WorkspaceRecord,
    iso_now,
    new_id,
)
from errors import ConflictError, NotFoundError, ValidationError

_OWNER_KINDS = {"expert", "workspace"}
_REVIEW_STATUSES = {"pending", "approved", "rejected"}


class MemoryCommitService:
    def __init__(self, sessions: sessionmaker):
        self.sessions = sessions

    @staticmethod
    def _owner(session, owner_kind: str, owner_id: str) -> None:
        if owner_kind not in _OWNER_KINDS:
            raise ValidationError(
                "memory_commit_owner_invalid",
                "长期记忆 owner 只能是 Expert 或 Workspace",
            )
        if owner_kind == "expert":
            if session.get(ExpertRecord, owner_id) is None:
                raise NotFoundError("expert_not_found", "Expert 不存在")
        elif session.get(WorkspaceRecord, owner_id) is None:
            raise NotFoundError("workspace_not_found", "Workspace 不存在")

    @staticmethod
    def _source(
        session,
        *,
        owner_kind: str,
        owner_id: str,
        source_conversation_id: str | None,
        source_run_id: str | None,
        source_attempt_id: str | None,
    ) -> tuple[str | None, str | None, str | None]:
        """补齐并校验来源链；来源 Conversation 必须与 owner 同作用域。"""

        conversation_id = source_conversation_id
        run_id = source_run_id
        attempt_id = source_attempt_id

        if attempt_id:
            attempt = session.get(RunAttemptRecord, attempt_id)
            if attempt is None:
                raise ValidationError("memory_commit_source_not_found", "来源 RunAttempt 不存在")
            if run_id and attempt.run_id != run_id:
                raise ValidationError("memory_commit_source_mismatch", "来源 Attempt 不属于指定 Run")
            run_id = attempt.run_id

        if run_id:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise ValidationError("memory_commit_source_not_found", "来源 Run 不存在")
            if conversation_id and run.conversation_id != conversation_id:
                raise ValidationError("memory_commit_source_mismatch", "来源 Run 不属于指定 Conversation")
            conversation_id = run.conversation_id

        if conversation_id:
            conversation = session.get(ConversationRecord, conversation_id)
            if conversation is None:
                raise ValidationError("memory_commit_source_not_found", "来源 Conversation 不存在")
            if owner_kind == "expert" and conversation.expert_owner_id != owner_id:
                raise ValidationError(
                    "memory_commit_owner_mismatch",
                    "来源 Conversation 不属于该 Expert",
                )
            if owner_kind == "workspace" and conversation.workspace_id != owner_id:
                raise ValidationError(
                    "memory_commit_owner_mismatch",
                    "来源 Conversation 不属于该 Workspace",
                )

        return conversation_id, run_id, attempt_id

    @staticmethod
    def _revision(session, owner_kind: str, owner_id: str, supersedes_id: str | None) -> int:
        if supersedes_id:
            previous = session.get(MemoryCommitRecord, supersedes_id)
            if previous is None or previous.owner_kind != owner_kind or previous.owner_id != owner_id:
                raise ValidationError(
                    "memory_commit_supersedes_invalid",
                    "supersedes_id 必须指向同一 owner 的长期记忆",
                )
            if previous.revoked_at is not None or previous.deleted_at is not None:
                raise ConflictError(
                    "memory_commit_supersedes_unavailable",
                    "不能替代已撤销或已删除的长期记忆",
                )
        latest = session.scalar(
            select(func.max(MemoryCommitRecord.revision)).where(
                MemoryCommitRecord.owner_kind == owner_kind,
                MemoryCommitRecord.owner_id == owner_id,
            )
        )
        highest = int(latest or 0)
        if supersedes_id:
            # 替代旧版本时仍取 owner 当前最大值，避免与已有 revision 的唯一键冲突。
            highest = max(highest, previous.revision)
        return highest + 1

    @staticmethod
    def _check_hash(content: str, content_hash: str) -> None:
        expected = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if content_hash != expected:
            raise ValidationError("memory_commit_hash_mismatch", "长期记忆内容 hash 不匹配")

    @staticmethod
    def _same_idempotent_request(
        record: MemoryCommitRecord,
        *,
        content_hash: str,
        actor_kind: str,
        actor_id: str,
        source_conversation_id: str | None,
        source_run_id: str | None,
        source_attempt_id: str | None,
        supersedes_id: str | None,
    ) -> bool:
        return (
            record.content_hash == content_hash
            and record.actor_kind == actor_kind
            and record.actor_id == actor_id
            and record.source_conversation_id == source_conversation_id
            and record.source_run_id == source_run_id
            and record.source_attempt_id == source_attempt_id
            and record.supersedes_id == supersedes_id
        )

    def list(
        self,
        owner_kind: str,
        owner_id: str,
        *,
        review_status: str | None = None,
        include_revoked: bool = False,
        include_deleted: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[MemoryCommitRecord]:
        if review_status is not None and review_status not in _REVIEW_STATUSES:
            raise ValidationError("memory_commit_review_invalid", "review_status 不合法")
        with self.sessions() as session:
            self._owner(session, owner_kind, owner_id)
            query = select(MemoryCommitRecord).where(
                MemoryCommitRecord.owner_kind == owner_kind,
                MemoryCommitRecord.owner_id == owner_id,
            )
            if review_status is not None:
                query = query.where(MemoryCommitRecord.review_status == review_status)
            if not include_revoked:
                query = query.where(MemoryCommitRecord.revoked_at.is_(None))
            if not include_deleted:
                query = query.where(MemoryCommitRecord.deleted_at.is_(None))
            query = (
                query.order_by(desc(MemoryCommitRecord.created_at), desc(MemoryCommitRecord.revision))
                .limit(max(1, min(limit, 100)))
                .offset(max(0, offset))
            )
            return list(session.scalars(query))

    def get(
        self,
        commit_id: str,
        owner_kind: str,
        owner_id: str,
        *,
        include_revoked: bool = False,
        include_deleted: bool = False,
    ) -> MemoryCommitRecord:
        with self.sessions() as session:
            self._owner(session, owner_kind, owner_id)
            record = session.get(MemoryCommitRecord, commit_id)
            if (
                record is None
                or record.owner_kind != owner_kind
                or record.owner_id != owner_id
                or (record.revoked_at is not None and not include_revoked)
                or (record.deleted_at is not None and not include_deleted)
            ):
                raise NotFoundError("memory_commit_not_found", "长期记忆提交不存在")
            return record

    def create(
        self,
        *,
        owner_kind: str,
        owner_id: str,
        source_conversation_id: str | None,
        source_run_id: str | None,
        source_attempt_id: str | None,
        actor_kind: str,
        actor_id: str,
        content: str,
        content_hash: str,
        supersedes_id: str | None,
        idempotency_key: str | None,
    ) -> MemoryCommitRecord:
        self._check_hash(content, content_hash)
        try:
            with self.sessions.begin() as session:
                self._owner(session, owner_kind, owner_id)
                conversation_id, run_id, attempt_id = self._source(
                    session,
                    owner_kind=owner_kind,
                    owner_id=owner_id,
                    source_conversation_id=source_conversation_id,
                    source_run_id=source_run_id,
                    source_attempt_id=source_attempt_id,
                )
                if idempotency_key:
                    existing = session.scalar(
                        select(MemoryCommitRecord).where(
                            MemoryCommitRecord.owner_kind == owner_kind,
                            MemoryCommitRecord.owner_id == owner_id,
                            MemoryCommitRecord.idempotency_key == idempotency_key,
                        )
                    )
                    if existing is not None:
                        if not self._same_idempotent_request(
                            existing,
                            content_hash=content_hash,
                            actor_kind=actor_kind,
                            actor_id=actor_id,
                            source_conversation_id=conversation_id,
                            source_run_id=run_id,
                            source_attempt_id=attempt_id,
                            supersedes_id=supersedes_id,
                        ):
                            raise ConflictError(
                                "memory_commit_idempotency_conflict",
                                "同一 idempotency_key 不能提交不同的长期记忆",
                            )
                        return existing
                revision = self._revision(session, owner_kind, owner_id, supersedes_id)
                record = MemoryCommitRecord(
                    id=new_id(),
                    owner_kind=owner_kind,
                    owner_id=owner_id,
                    source_conversation_id=conversation_id,
                    source_run_id=run_id,
                    source_attempt_id=attempt_id,
                    actor_kind=actor_kind,
                    actor_id=actor_id,
                    content=content,
                    content_hash=content_hash,
                    revision=revision,
                    review_status="pending",
                    created_at=iso_now(),
                    supersedes_id=supersedes_id,
                    copied_from_id=None,
                    idempotency_key=idempotency_key,
                )
                session.add(record)
                session.flush()
                return record
        except IntegrityError as exc:
            if idempotency_key:
                # 并发插入同一幂等键时，唯一索引会让其中一个事务失败；回读已提交
                # 的同一请求，只有在内容/actor/来源不同时才报告幂等冲突。
                with self.sessions() as session:
                    conversation_id, run_id, attempt_id = self._source(
                        session,
                        owner_kind=owner_kind,
                        owner_id=owner_id,
                        source_conversation_id=source_conversation_id,
                        source_run_id=source_run_id,
                        source_attempt_id=source_attempt_id,
                    )
                    existing = session.scalar(
                        select(MemoryCommitRecord).where(
                            MemoryCommitRecord.owner_kind == owner_kind,
                            MemoryCommitRecord.owner_id == owner_id,
                            MemoryCommitRecord.idempotency_key == idempotency_key,
                        )
                    )
                    if existing is not None:
                        if not self._same_idempotent_request(
                            existing,
                            content_hash=content_hash,
                            actor_kind=actor_kind,
                            actor_id=actor_id,
                            source_conversation_id=conversation_id,
                            source_run_id=run_id,
                            source_attempt_id=attempt_id,
                            supersedes_id=supersedes_id,
                        ):
                            raise ConflictError(
                                "memory_commit_idempotency_conflict",
                                "同一 idempotency_key 不能提交不同的长期记忆",
                            ) from exc
                        return existing
            raise ConflictError(
                "memory_commit_conflict",
                "长期记忆 revision 或幂等键并发冲突，请重试",
            ) from exc

    def copy(
        self,
        *,
        commit_id: str,
        source_owner_kind: str,
        source_owner_id: str,
        target_owner_kind: str,
        target_owner_id: str,
        actor_kind: str,
        actor_id: str,
        idempotency_key: str | None,
    ) -> MemoryCommitRecord:
        try:
            with self.sessions.begin() as session:
                self._owner(session, source_owner_kind, source_owner_id)
                self._owner(session, target_owner_kind, target_owner_id)
                source = session.get(MemoryCommitRecord, commit_id)
                if source is None or source.owner_kind != source_owner_kind or source.owner_id != source_owner_id:
                    raise NotFoundError("memory_commit_not_found", "长期记忆提交不存在")
                if source.revoked_at is not None or source.deleted_at is not None:
                    raise ConflictError("memory_commit_copy_source_invalid", "不能复制已撤销或已删除的长期记忆")
                if source.review_status != "approved":
                    raise ConflictError(
                        "memory_commit_copy_unreviewed",
                        "跨作用域复制只能使用已审查通过的长期记忆",
                    )
                if idempotency_key:
                    existing = session.scalar(
                        select(MemoryCommitRecord).where(
                            MemoryCommitRecord.owner_kind == target_owner_kind,
                            MemoryCommitRecord.owner_id == target_owner_id,
                            MemoryCommitRecord.idempotency_key == idempotency_key,
                        )
                    )
                    if existing is not None:
                        if existing.copied_from_id != source.id or existing.content_hash != source.content_hash:
                            raise ConflictError(
                                "memory_commit_idempotency_conflict",
                                "同一 idempotency_key 不能提交不同的长期记忆",
                            )
                        return existing
                existing_copy = session.scalar(
                    select(MemoryCommitRecord).where(
                        MemoryCommitRecord.copied_from_id == source.id,
                        MemoryCommitRecord.owner_kind == target_owner_kind,
                        MemoryCommitRecord.owner_id == target_owner_id,
                        MemoryCommitRecord.deleted_at.is_(None),
                    )
                )
                if existing_copy is not None:
                    return existing_copy
                revision = self._revision(session, target_owner_kind, target_owner_id, None)
                record = MemoryCommitRecord(
                    id=new_id(),
                    owner_kind=target_owner_kind,
                    owner_id=target_owner_id,
                    source_conversation_id=source.source_conversation_id,
                    source_run_id=source.source_run_id,
                    source_attempt_id=source.source_attempt_id,
                    actor_kind=actor_kind,
                    actor_id=actor_id,
                    content=source.content,
                    content_hash=source.content_hash,
                    revision=revision,
                    review_status="pending",
                    created_at=iso_now(),
                    supersedes_id=None,
                    copied_from_id=source.id,
                    idempotency_key=idempotency_key,
                )
                session.add(record)
                session.flush()
                return record
        except IntegrityError as exc:
            raise ConflictError(
                "memory_commit_conflict",
                "长期记忆 revision 或幂等键并发冲突，请重试",
            ) from exc

    def review(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        decision: str,
        actor_kind: str,
        actor_id: str,
    ) -> MemoryCommitRecord:
        with self.sessions.begin() as session:
            record = self._owned_record(session, commit_id, owner_kind, owner_id)
            if record.deleted_at is not None:
                raise ConflictError("memory_commit_deleted", "已删除的长期记忆不能审查")
            if record.revoked_at is not None:
                raise ConflictError("memory_commit_revoked", "已撤销的长期记忆不能审查")
            if record.review_status == decision:
                return record
            if record.review_status != "pending":
                raise ConflictError("memory_commit_review_final", "该长期记忆已完成审查")
            record.review_status = decision
            record.reviewed_at = iso_now()
            record.reviewed_by_kind = actor_kind
            record.reviewed_by_id = actor_id
            return record

    def revoke(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str,
        actor_id: str,
    ) -> MemoryCommitRecord:
        with self.sessions.begin() as session:
            record = self._owned_record(session, commit_id, owner_kind, owner_id)
            if record.deleted_at is not None:
                raise ConflictError("memory_commit_deleted", "已删除的长期记忆不能撤销")
            if record.revoked_at is not None:
                return record
            now = iso_now()
            record.revoked_at = now
            record.revoked_by_kind = actor_kind
            record.revoked_by_id = actor_id
            return record

    def delete(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str,
        actor_id: str,
    ) -> None:
        with self.sessions.begin() as session:
            record = self._owned_record(session, commit_id, owner_kind, owner_id)
            if record.deleted_at is not None:
                return
            record.deleted_at = iso_now()
            record.deleted_by_kind = actor_kind
            record.deleted_by_id = actor_id

    @staticmethod
    def _owned_record(
        session,
        commit_id: str,
        owner_kind: str,
        owner_id: str,
    ) -> MemoryCommitRecord:
        record = session.get(MemoryCommitRecord, commit_id)
        if record is None or record.owner_kind != owner_kind or record.owner_id != owner_id:
            raise NotFoundError("memory_commit_not_found", "长期记忆提交不存在")
        return record
