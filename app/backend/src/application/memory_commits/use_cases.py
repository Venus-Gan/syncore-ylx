from __future__ import annotations

import hashlib

from application.memory_commits.ports import MemoryCommitReader, MemoryCommitWriter
from application.views import MemoryCommitView
from errors import ValidationError

_ALLOWED_OWNER_KINDS = {"expert", "workspace"}
_ALLOWED_ACTOR_KINDS = {"user", "runtime"}
_REVIEW_DECISIONS = {"approved", "rejected"}
_MAX_CONTENT_CHARS = 100_000


def _owner_kind(value: str) -> str:
    if value not in _ALLOWED_OWNER_KINDS:
        raise ValidationError(
            "memory_commit_owner_invalid",
            "长期记忆 owner 只能是 Expert 或 Workspace",
        )
    return value


def _actor(actor_kind: str, actor_id: str, *, reviewer: bool = False) -> tuple[str, str]:
    if actor_kind not in _ALLOWED_ACTOR_KINDS:
        raise ValidationError("memory_commit_actor_invalid", "actor_kind 只能是 user 或 runtime")
    if reviewer and actor_kind != "user":
        raise ValidationError("memory_commit_review_forbidden", "审查、撤销与删除只能由用户显式执行")
    clean_id = actor_id.strip()
    if not clean_id:
        raise ValidationError("memory_commit_actor_invalid", "actor_id 不能为空")
    return actor_kind, clean_id


def _content(value: str) -> tuple[str, str]:
    if not value.strip():
        raise ValidationError("memory_commit_content_empty", "长期记忆内容不能为空")
    if len(value) > _MAX_CONTENT_CHARS:
        raise ValidationError(
            "memory_commit_content_too_large",
            f"长期记忆内容不能超过 {_MAX_CONTENT_CHARS} 字符",
        )
    return value, hashlib.sha256(value.encode("utf-8")).hexdigest()


def _idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    clean = value.strip()
    if not clean:
        return None
    if len(clean) > 120:
        raise ValidationError("memory_commit_idempotency_invalid", "idempotency_key 不能超过 120 字符")
    return clean


class MemoryCommitQueries:
    """按 owner 读取长期记忆；默认过滤已撤销与已删除提交。"""

    def __init__(self, store: MemoryCommitReader):
        self.store = store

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
    ) -> list[MemoryCommitView]:
        return self.store.list(
            _owner_kind(owner_kind),
            owner_id,
            review_status=review_status,
            include_revoked=include_revoked,
            include_deleted=include_deleted,
            limit=limit,
            offset=offset,
        )

    def get(
        self,
        commit_id: str,
        owner_kind: str,
        owner_id: str,
        *,
        include_revoked: bool = False,
        include_deleted: bool = False,
    ) -> MemoryCommitView:
        return self.store.get(
            commit_id,
            _owner_kind(owner_kind),
            owner_id,
            include_revoked=include_revoked,
            include_deleted=include_deleted,
        )


class MemoryCommitCommands:
    """显式提交长期记忆；只有 application 用例调用写入 port。"""

    def __init__(self, store: MemoryCommitWriter):
        self.store = store

    def create(
        self,
        *,
        owner_kind: str,
        owner_id: str,
        source_conversation_id: str | None = None,
        source_run_id: str | None = None,
        source_attempt_id: str | None = None,
        actor_kind: str = "user",
        actor_id: str = "local-user",
        content: str,
        supersedes_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> MemoryCommitView:
        clean_actor_kind, clean_actor_id = _actor(actor_kind, actor_id)
        clean_content, content_hash = _content(content)
        if clean_actor_kind == "runtime" and not (source_conversation_id or source_run_id or source_attempt_id):
            raise ValidationError(
                "memory_commit_source_required",
                "runtime 候选事实必须记录来源 Conversation、Run 或 Attempt",
            )
        return self.store.create(
            owner_kind=_owner_kind(owner_kind),
            owner_id=owner_id,
            source_conversation_id=source_conversation_id,
            source_run_id=source_run_id,
            source_attempt_id=source_attempt_id,
            actor_kind=clean_actor_kind,
            actor_id=clean_actor_id,
            content=clean_content,
            content_hash=content_hash,
            supersedes_id=supersedes_id,
            idempotency_key=_idempotency_key(idempotency_key),
        )

    def copy(
        self,
        commit_id: str,
        *,
        source_owner_kind: str,
        source_owner_id: str,
        target_owner_kind: str,
        target_owner_id: str,
        actor_kind: str = "user",
        actor_id: str = "local-user",
        idempotency_key: str | None = None,
    ) -> MemoryCommitView:
        source_kind = _owner_kind(source_owner_kind)
        target_kind = _owner_kind(target_owner_kind)
        clean_actor_kind, clean_actor_id = _actor(actor_kind, actor_id, reviewer=True)
        if source_kind == target_kind and source_owner_id == target_owner_id:
            raise ValidationError(
                "memory_commit_copy_same_owner",
                "跨作用域复制必须指定不同的 Expert 或 Workspace",
            )
        return self.store.copy(
            commit_id=commit_id,
            source_owner_kind=source_kind,
            source_owner_id=source_owner_id,
            target_owner_kind=target_kind,
            target_owner_id=target_owner_id,
            actor_kind=clean_actor_kind,
            actor_id=clean_actor_id,
            idempotency_key=_idempotency_key(idempotency_key),
        )

    def review(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        decision: str,
        actor_kind: str = "user",
        actor_id: str = "local-user",
    ) -> MemoryCommitView:
        if decision not in _REVIEW_DECISIONS:
            raise ValidationError(
                "memory_commit_review_invalid",
                "审查结论只能是 approved 或 rejected",
            )
        clean_actor_kind, clean_actor_id = _actor(actor_kind, actor_id, reviewer=True)
        return self.store.review(
            commit_id,
            owner_kind=_owner_kind(owner_kind),
            owner_id=owner_id,
            decision=decision,
            actor_kind=clean_actor_kind,
            actor_id=clean_actor_id,
        )

    def revoke(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str = "user",
        actor_id: str = "local-user",
    ) -> MemoryCommitView:
        clean_actor_kind, clean_actor_id = _actor(actor_kind, actor_id, reviewer=True)
        return self.store.revoke(
            commit_id,
            owner_kind=_owner_kind(owner_kind),
            owner_id=owner_id,
            actor_kind=clean_actor_kind,
            actor_id=clean_actor_id,
        )

    def delete(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str = "user",
        actor_id: str = "local-user",
    ) -> None:
        clean_actor_kind, clean_actor_id = _actor(actor_kind, actor_id, reviewer=True)
        self.store.delete(
            commit_id,
            owner_kind=_owner_kind(owner_kind),
            owner_id=owner_id,
            actor_kind=clean_actor_kind,
            actor_id=clean_actor_id,
        )
