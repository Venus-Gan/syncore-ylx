from __future__ import annotations

from typing import Protocol

from application.views import MemoryCommitView


class MemoryCommitReader(Protocol):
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
    ) -> list[MemoryCommitView]: ...

    def get(
        self,
        commit_id: str,
        owner_kind: str,
        owner_id: str,
        *,
        include_revoked: bool = False,
        include_deleted: bool = False,
    ) -> MemoryCommitView: ...


class MemoryCommitWriter(Protocol):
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
    ) -> MemoryCommitView: ...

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
    ) -> MemoryCommitView: ...

    def review(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        decision: str,
        actor_kind: str,
        actor_id: str,
    ) -> MemoryCommitView: ...

    def revoke(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str,
        actor_id: str,
    ) -> MemoryCommitView: ...

    def delete(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str,
        actor_id: str,
    ) -> None: ...
