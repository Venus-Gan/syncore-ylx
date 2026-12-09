from __future__ import annotations

from pathlib import Path

from sqlalchemy import desc, select, update
from sqlalchemy.orm import Session

from db_models import (
    ExpertRecord,
    LegacyProfileRecord,
    WorkspaceRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
)
from errors import WorkbenchError
from persistence.runtime_identity import ensure_workspace_runtime_config


class WorkspaceRepository:
    """Workspace、WRC 与冻结旧 agent_profiles 的持久化细节；事务由调用方持有。"""

    def ensure(self, session: Session, root_path: Path | str, name: str, kind: str = "user") -> WorkspaceRecord:
        resolved = Path(root_path).expanduser().resolve()
        workspace = self.get_by_root(session, resolved)
        if workspace is None:
            workspace = WorkspaceRecord(
                name=name,
                root_path=str(resolved),
                kind=kind,
                last_opened_at=iso_now(),
            )
            session.add(workspace)
            session.flush()
        elif workspace.archived_at is None:
            workspace.last_opened_at = iso_now()
            workspace.updated_at = iso_now()
        return workspace

    def get_by_root(self, session: Session, root_path: Path | str) -> WorkspaceRecord | None:
        resolved = Path(root_path).expanduser().resolve()
        return session.scalar(select(WorkspaceRecord).where(WorkspaceRecord.root_path == str(resolved)))

    def get(self, session: Session, workspace_id: str) -> WorkspaceRecord:
        workspace = session.get(WorkspaceRecord, workspace_id)
        if workspace is None:
            raise WorkbenchError("workspace_not_found", "Workspace 不存在", 404)
        return workspace

    def list(self, session: Session, archived: bool = False) -> list[WorkspaceRecord]:
        query = select(WorkspaceRecord)
        query = query.where(
            WorkspaceRecord.archived_at.is_not(None) if archived else WorkspaceRecord.archived_at.is_(None)
        )
        return list(
            session.scalars(
                query.order_by(
                    desc(WorkspaceRecord.last_opened_at),
                    WorkspaceRecord.created_at,
                )
            )
        )

    def latest_active(self, session: Session) -> list[WorkspaceRecord]:
        return list(
            session.scalars(
                select(WorkspaceRecord)
                .where(WorkspaceRecord.archived_at.is_(None))
                .order_by(WorkspaceRecord.created_at)
            )
        )

    def legacy_default_profile(self, session: Session, workspace_id: str) -> LegacyProfileRecord | None:
        """读取冻结的旧 default Profile；仅用于迁移与 09 清理。"""
        return session.scalar(
            select(LegacyProfileRecord).where(
                LegacyProfileRecord.workspace_id == workspace_id,
                LegacyProfileRecord.kind == "default",
            )
        )

    def get_runtime_config(self, session: Session, workspace_id: str) -> WorkspaceRuntimeConfigRecord:
        config = session.scalar(
            select(WorkspaceRuntimeConfigRecord).where(
                WorkspaceRuntimeConfigRecord.workspace_id == workspace_id,
            )
        )
        if config is None:
            raise WorkbenchError("runtime_config_not_found", "Workspace 缺少运行配置", 500)
        return config

    def ensure_default_runtime_config(
        self,
        session: Session,
        legacy_profile: LegacyProfileRecord,
        *,
        data_dir: Path | None = None,
    ) -> WorkspaceRuntimeConfigRecord | None:
        return ensure_workspace_runtime_config(session, legacy_profile, data_dir=data_dir)

    def get_legacy_profile(self, session: Session, legacy_profile_id: str) -> LegacyProfileRecord:
        legacy_profile = session.get(LegacyProfileRecord, legacy_profile_id)
        if legacy_profile is None:
            raise WorkbenchError("profile_not_found", "旧 Profile 记录不存在", 404)
        return legacy_profile

    def list_legacy_profiles(self, session: Session) -> list[LegacyProfileRecord]:
        return list(
            session.scalars(
                select(LegacyProfileRecord).order_by(
                    LegacyProfileRecord.workspace_id,
                    LegacyProfileRecord.created_at,
                )
            )
        )

    def runtime_config_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return set(
            session.scalars(
                select(WorkspaceRuntimeConfigRecord.runtime_id).where(
                    WorkspaceRuntimeConfigRecord.provider_id == provider_id,
                )
            )
        )

    def expert_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return set(session.scalars(select(ExpertRecord.id).where(ExpertRecord.provider_id == provider_id)))

    def runtime_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        """返回当前 Expert 与 WRC 的运行身份 ID，不读取旧 agent_profiles。"""
        runtime_ids = self.expert_ids_for_provider(session, provider_id)
        runtime_ids.update(self.runtime_config_ids_for_provider(session, provider_id))
        return runtime_ids

    def detach_provider(self, session: Session, provider_id: str) -> set[str]:
        """解除 Expert 与 WRC 的当前绑定；历史 Run 快照保持不变。"""
        runtime_ids = self.runtime_ids_for_provider(session, provider_id)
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
        session.execute(
            update(WorkspaceRuntimeConfigRecord)
            .where(WorkspaceRuntimeConfigRecord.provider_id == provider_id)
            .values(
                provider_id=None,
                thinking=None,
                reasoning_level=None,
                runtime_revision=WorkspaceRuntimeConfigRecord.runtime_revision + 1,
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
        session.execute(
            update(WorkspaceRuntimeConfigRecord)
            .where(WorkspaceRuntimeConfigRecord.runtime_id.in_(runtime_ids))
            .values(
                runtime_revision=WorkspaceRuntimeConfigRecord.runtime_revision + 1,
                updated_at=iso_now(),
            )
        )
