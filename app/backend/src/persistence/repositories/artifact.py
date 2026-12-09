from __future__ import annotations

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from db_models import ArtifactRecord, RunRecord


class ArtifactRepository:
    """Artifact 元数据的持久化细节；事务由调用方持有。"""

    def save(
        self,
        session: Session,
        run: RunRecord,
        profile_id: str,
        name: str,
        relative_path: str,
        content_type: str,
        size: int,
        *,
        root_kind: str = "agent_home",
        content_hash: str | None = None,
    ) -> ArtifactRecord:
        artifact = ArtifactRecord(
            profile_id=profile_id,
            run_id=run.id,
            name=name,
            root_kind=root_kind,
            relative_path=relative_path,
            content_type=content_type,
            size=size,
            content_hash=content_hash,
        )
        session.add(artifact)
        session.flush()
        return artifact

    def list_for_profile(self, session: Session, profile_id: str) -> list[ArtifactRecord]:
        return list(
            session.scalars(
                select(ArtifactRecord)
                .where(ArtifactRecord.profile_id == profile_id)
                .order_by(desc(ArtifactRecord.created_at))
            )
        )
