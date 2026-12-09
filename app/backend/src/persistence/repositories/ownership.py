from __future__ import annotations

from sqlalchemy.orm import Session

from db_models import LegacyProfileExpertMapRecord, LegacyProfileRecord


def legacy_profile_ownership(
    session: Session,
    legacy_profile: LegacyProfileRecord,
) -> tuple[str | None, str | None]:
    """从冻结的旧 Profile 记录生成迁移期所有权；default 归 Workspace，用户 Expert 归新 Expert ID。"""
    if legacy_profile.kind == "default":
        return legacy_profile.workspace_id, None
    mapping = session.get(LegacyProfileExpertMapRecord, legacy_profile.id)
    return None, mapping.expert_id if mapping is not None else None
