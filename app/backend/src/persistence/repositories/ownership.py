from __future__ import annotations

from sqlalchemy.orm import Session

from db_models import AgentProfileRecord, LegacyProfileExpertMapRecord


def profile_ownership(session: Session, profile: AgentProfileRecord) -> tuple[str | None, str | None]:
    """生成迁移期影子所有权；default 归 Workspace，用户 Expert 归新 Expert ID。"""
    if profile.kind == "default":
        return profile.workspace_id, None
    mapping = session.get(LegacyProfileExpertMapRecord, profile.id)
    return None, mapping.expert_id if mapping is not None else None
