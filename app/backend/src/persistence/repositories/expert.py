from __future__ import annotations

from sqlalchemy import desc, select, update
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
        description: str | None,
        description_set: bool,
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
        # runtime_revision 只表示执行配置代次：prompt/provider/model/thinking/
        # reasoning_level 变化递增；名称等展示字段不改变运行快照，不递增。
        material_change = False
        if name is not None and expert.name != name:
            expert.name = name
        if description_set and expert.description != description:
            # 描述只是展示字段，不进入运行快照，也不递增 runtime_revision。
            expert.description = description
        if prompt is not None and expert.prompt != prompt:
            expert.prompt = prompt
            material_change = True
        if provider_id_set and expert.provider_id != provider_id:
            expert.provider_id = provider_id
            material_change = True
        if model is not None and expert.model != model:
            expert.model = model
            material_change = True
        if thinking_set and expert.thinking != thinking:
            expert.thinking = thinking
            material_change = True
        if reasoning_level_set and expert.reasoning_level != reasoning_level:
            expert.reasoning_level = reasoning_level
            material_change = True
        if material_change:
            expert.runtime_revision = (expert.runtime_revision or 1) + 1
        expert.updated_at = iso_now()
        return expert

    def ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return set(session.scalars(select(ExpertRecord.id).where(ExpertRecord.provider_id == provider_id)))

    def detach_provider(self, session: Session, provider_id: str) -> set[str]:
        runtime_ids = self.ids_for_provider(session, provider_id)
        session.execute(
            update(ExpertRecord)
            .where(ExpertRecord.provider_id == provider_id)
            .values(
                provider_id=None,
                thinking=None,
                reasoning_level=None,
                runtime_revision=ExpertRecord.runtime_revision + 1,
                updated_at=iso_now(),
            )
        )
        return runtime_ids

    def bump_runtime_revisions(self, session: Session, runtime_ids: set[str]) -> None:
        if not runtime_ids:
            return
        experts = list(session.scalars(select(ExpertRecord).where(ExpertRecord.id.in_(runtime_ids))))
        for expert in experts:
            expert.runtime_revision = (expert.runtime_revision or 1) + 1
