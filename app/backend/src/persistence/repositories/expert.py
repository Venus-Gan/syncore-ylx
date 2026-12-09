from __future__ import annotations

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from db_models import ExpertRecord, iso_now
from errors import WorkbenchError


class ExpertRepository:
    """用户 Expert 的持久化细节；default Workspace 配置不在本仓储。"""

    def list(self, session: Session) -> list[ExpertRecord]:
        return list(
            session.scalars(select(ExpertRecord).order_by(desc(ExpertRecord.updated_at), ExpertRecord.created_at))
        )

    def get(self, session: Session, expert_id: str) -> ExpertRecord:
        expert = session.get(ExpertRecord, expert_id)
        if expert is None:
            raise WorkbenchError("expert_not_found", "Expert 不存在", 404)
        return expert

    def update(
        self,
        session: Session,
        expert_id: str,
        name: str | None,
        prompt: str | None,
        provider_id: str | None,
        model: str | None,
        provider_id_set: bool,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ExpertRecord:
        expert = self.get(session, expert_id)
        material_change = False
        if name is not None and expert.name != name:
            expert.name = name
            material_change = True
        if prompt is not None and expert.prompt != prompt:
            expert.prompt = prompt
            material_change = True
        if provider_id_set:
            expert.provider_id = provider_id
        if model is not None:
            expert.model = model
        if thinking_set:
            expert.thinking = thinking
        if reasoning_level_set:
            expert.reasoning_level = reasoning_level
        if material_change:
            expert.runtime_revision = (expert.runtime_revision or 1) + 1
        expert.updated_at = iso_now()
        return expert
