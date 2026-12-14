from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response

from api.dependencies import services
from schemas import (
    MemoryActorKind,
    MemoryCommitActor,
    MemoryCommitCopy,
    MemoryCommitCreate,
    MemoryCommitDTO,
    MemoryCommitReview,
    MemoryOwnerKind,
    MemoryReviewStatus,
)

router = APIRouter()


@router.get("/workbench/memory-commits", response_model=list[MemoryCommitDTO])
def memory_commits(
    request: Request,
    owner_kind: MemoryOwnerKind,
    owner_id: str,
    review_status: MemoryReviewStatus | None = None,
    include_revoked: bool = False,
    include_deleted: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    return services(request).memory_commits.list(
        owner_kind,
        owner_id,
        review_status=review_status,
        include_revoked=include_revoked,
        include_deleted=include_deleted,
        limit=limit,
        offset=offset,
    )


@router.post("/workbench/memory-commits", response_model=MemoryCommitDTO, status_code=201)
def create_memory_commit(body: MemoryCommitCreate, request: Request):
    return services(request).memory_commit_commands.create(
        owner_kind=body.owner_kind,
        owner_id=body.owner_id,
        source_conversation_id=body.source_conversation_id,
        source_run_id=body.source_run_id,
        source_attempt_id=body.source_attempt_id,
        actor_kind=body.actor_kind,
        actor_id=body.actor_id,
        content=body.content,
        supersedes_id=body.supersedes_id,
        idempotency_key=body.idempotency_key,
    )


@router.get("/workbench/memory-commits/{commit_id}", response_model=MemoryCommitDTO)
def memory_commit(
    commit_id: str,
    request: Request,
    owner_kind: MemoryOwnerKind,
    owner_id: str,
    include_revoked: bool = False,
    include_deleted: bool = False,
):
    return services(request).memory_commits.get(
        commit_id,
        owner_kind,
        owner_id,
        include_revoked=include_revoked,
        include_deleted=include_deleted,
    )


@router.post(
    "/workbench/memory-commits/{commit_id}/review",
    response_model=MemoryCommitDTO,
)
def review_memory_commit(
    commit_id: str,
    body: MemoryCommitReview,
    request: Request,
    owner_kind: MemoryOwnerKind,
    owner_id: str,
):
    return services(request).memory_commit_commands.review(
        commit_id,
        owner_kind=owner_kind,
        owner_id=owner_id,
        decision=body.decision,
        actor_kind=body.actor_kind,
        actor_id=body.actor_id,
    )


@router.post(
    "/workbench/memory-commits/{commit_id}/revoke",
    response_model=MemoryCommitDTO,
)
def revoke_memory_commit(
    commit_id: str,
    body: MemoryCommitActor,
    request: Request,
    owner_kind: MemoryOwnerKind,
    owner_id: str,
):
    return services(request).memory_commit_commands.revoke(
        commit_id,
        owner_kind=owner_kind,
        owner_id=owner_id,
        actor_kind=body.actor_kind,
        actor_id=body.actor_id,
    )


@router.post(
    "/workbench/memory-commits/{commit_id}/copy",
    response_model=MemoryCommitDTO,
    status_code=201,
)
def copy_memory_commit(commit_id: str, body: MemoryCommitCopy, request: Request):
    return services(request).memory_commit_commands.copy(
        commit_id,
        source_owner_kind=body.source_owner_kind,
        source_owner_id=body.source_owner_id,
        target_owner_kind=body.target_owner_kind,
        target_owner_id=body.target_owner_id,
        actor_kind=body.actor_kind,
        actor_id=body.actor_id,
        idempotency_key=body.idempotency_key,
    )


@router.delete("/workbench/memory-commits/{commit_id}", status_code=204)
def delete_memory_commit(
    commit_id: str,
    request: Request,
    owner_kind: MemoryOwnerKind,
    owner_id: str,
    actor_kind: MemoryActorKind = "user",
    actor_id: str = "local-user",
):
    services(request).memory_commit_commands.delete(
        commit_id,
        owner_kind=owner_kind,
        owner_id=owner_id,
        actor_kind=actor_kind,
        actor_id=actor_id,
    )
    return Response(status_code=204)
