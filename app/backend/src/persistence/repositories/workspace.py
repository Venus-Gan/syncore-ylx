from __future__ import annotations

from pathlib import Path

from sqlalchemy import desc, select, update
from sqlalchemy.orm import Session

from db_models import AgentProfileRecord, WorkspaceRecord, WorkspaceRuntimeConfigRecord, iso_now
from errors import WorkbenchError
from persistence.runtime_identity import ensure_workspace_runtime_config


class WorkspaceRepository:
    """Workspace 及其默认 AgentProfile 的持久化细节；事务由调用方持有。"""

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

    def default_profile(self, session: Session, workspace_id: str) -> AgentProfileRecord | None:
        return session.scalar(
            select(AgentProfileRecord).where(
                AgentProfileRecord.workspace_id == workspace_id,
                AgentProfileRecord.kind == "default",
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
        profile: AgentProfileRecord,
        *,
        data_dir: Path | None = None,
    ) -> WorkspaceRuntimeConfigRecord | None:
        return ensure_workspace_runtime_config(session, profile, data_dir=data_dir)

    def get_profile(self, session: Session, profile_id: str) -> AgentProfileRecord:
        profile = session.get(AgentProfileRecord, profile_id)
        if profile is None:
            raise WorkbenchError("profile_not_found", "AgentProfile 不存在", 404)
        return profile

    def list_profiles(self, session: Session) -> list[AgentProfileRecord]:
        return list(
            session.scalars(
                select(AgentProfileRecord).order_by(
                    AgentProfileRecord.workspace_id,
                    AgentProfileRecord.created_at,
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

    def profile_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return set(session.scalars(select(AgentProfileRecord.id).where(AgentProfileRecord.provider_id == provider_id)))

    def bound_config_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        """当前仍绑定 Provider 的运行配置；冻结的 default Profile 不算。"""
        profile_ids = set(
            session.scalars(
                select(AgentProfileRecord.id).where(
                    AgentProfileRecord.provider_id == provider_id,
                    AgentProfileRecord.kind != "default",
                )
            )
        )
        profile_ids.update(self.runtime_config_ids_for_provider(session, provider_id))
        return profile_ids

    def profiles_for_provider(self, session: Session, provider_id: str) -> set[str]:
        profile_ids = self.profile_ids_for_provider(session, provider_id)
        profile_ids.update(self.runtime_config_ids_for_provider(session, provider_id))
        return profile_ids

    def reference_ids_for_provider(self, session: Session, provider_id: str) -> set[str]:
        return self.profiles_for_provider(session, provider_id)

    def detach_provider(self, session: Session, provider_id: str) -> set[str]:
        """解除当前绑定并返回需要失效的 Profile；历史 Run 快照保持不变。"""
        profile_ids = self.profiles_for_provider(session, provider_id)
        session.execute(
            update(AgentProfileRecord)
            .where(AgentProfileRecord.provider_id == provider_id)
            .values(
                provider_id=None,
                thinking=None,
                reasoning_level=None,
                runtime_revision=AgentProfileRecord.runtime_revision + 1,
                updated_at=iso_now(),
            )
        )
        # 过渡镜像：05 切到 WRC 写路径前，旧 Profile 的解绑必须同步默认运行配置。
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
        return profile_ids

    def bump_runtime_revisions(self, session: Session, profile_ids: set[str]) -> None:
        if not profile_ids:
            return
        profiles = list(session.scalars(select(AgentProfileRecord).where(AgentProfileRecord.id.in_(profile_ids))))
        for profile in profiles:
            profile.runtime_revision = (profile.runtime_revision or 1) + 1
        session.execute(
            update(WorkspaceRuntimeConfigRecord)
            .where(WorkspaceRuntimeConfigRecord.legacy_profile_id.in_(profile_ids))
            .values(
                runtime_revision=WorkspaceRuntimeConfigRecord.runtime_revision + 1,
                updated_at=iso_now(),
            )
        )
