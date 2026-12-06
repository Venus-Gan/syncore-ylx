from __future__ import annotations

import os
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from db_models import (
    A2UIMessageRecord,
    AgentProfileRecord,
    ArtifactRecord,
    ConversationRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
    WorkspaceRecord,
    iso_now,
    new_id,
)
from errors import ConflictError, NotFoundError, ValidationError
from store import ACTIVE_STATUSES, DEFAULT_PROFILE_NAME, DEFAULT_PROFILE_PROMPT


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path.resolve()


def create_default_profile(
    session: Session,
    workspace: WorkspaceRecord,
    data_dir: Path,
    model: str,
) -> AgentProfileRecord:
    profile_id = new_id()
    profile = AgentProfileRecord(
        id=profile_id,
        workspace_id=workspace.id,
        kind="default",
        name=DEFAULT_PROFILE_NAME,
        model=model,
        provider_id=None,
        prompt=DEFAULT_PROFILE_PROMPT,
        agent_home=str(data_dir / "agents" / profile_id),
    )
    session.add(profile)
    session.flush()
    private_dir(Path(profile.agent_home))
    return profile


class WorkspaceService:
    """Workspace 生命周期与目录归属的应用服务。"""

    def __init__(self, sessions: sessionmaker, data_dir: Path, default_model: str):
        self.sessions = sessions
        self.data_dir = data_dir.resolve()
        self.default_model = default_model

    def list(self) -> list[WorkspaceRecord]:
        with self.sessions() as session:
            return list(
                session.scalars(
                    select(WorkspaceRecord).order_by(
                        WorkspaceRecord.last_opened_at.desc(),
                        WorkspaceRecord.created_at,
                    )
                )
            )

    def current_id(self) -> str:
        workspaces = self.list()
        if not workspaces:
            raise NotFoundError("workspace_not_found", "当前没有可用 Workspace")
        return workspaces[0].id

    def get(self, workspace_id: str) -> WorkspaceRecord:
        with self.sessions() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            return workspace

    def create(self, root_path: str, name: str | None) -> WorkspaceRecord:
        path = Path(root_path).expanduser()
        if not path.is_absolute():
            raise ValidationError("workspace_path_invalid", "Workspace 必须是绝对路径")
        if path.exists() and not path.is_dir():
            raise ValidationError("workspace_path_invalid", "Workspace 路径不是目录")
        resolved = path.resolve()
        if resolved == self.data_dir or self.data_dir in resolved.parents:
            raise ValidationError("workspace_path_invalid", "Workspace 不能位于应用数据根内")
        path.mkdir(parents=True, exist_ok=True)
        with self.sessions.begin() as session:
            duplicate = session.scalar(select(WorkspaceRecord).where(WorkspaceRecord.root_path == str(resolved)))
            if duplicate is not None:
                raise ConflictError("workspace_exists", f"该目录已是工作区「{duplicate.name}」")
            clean_name = (name or resolved.name or "").strip()
            if not clean_name:
                raise ValidationError("workspace_name_invalid", "Workspace 名称不能为空")
            now = iso_now()
            workspace = WorkspaceRecord(
                name=clean_name,
                root_path=str(resolved),
                kind="user",
                last_opened_at=now,
                created_at=now,
                updated_at=now,
            )
            session.add(workspace)
            session.flush()
            create_default_profile(session, workspace, self.data_dir, self.default_model)
            return workspace

    def update(self, workspace_id: str, name: str | None = None, a2ui_enabled: bool | None = None) -> WorkspaceRecord:
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            if name is not None:
                clean_name = name.strip()
                if not clean_name:
                    raise ValidationError("workspace_name_invalid", "Workspace 名称不能为空")
                workspace.name = clean_name
            if a2ui_enabled is not None:
                workspace.a2ui_enabled = bool(a2ui_enabled)
            workspace.updated_at = iso_now()
            return workspace

    def activate(self, workspace_id: str) -> WorkspaceRecord:
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            now = iso_now()
            workspace.last_opened_at = now
            workspace.updated_at = now
            return workspace

    def delete(self, workspace_id: str, delete_agent_home: bool = False) -> None:
        if workspace_id == self.current_id():
            raise ConflictError("workspace_active", "当前工作区不能删除，请先切换到其他工作区")
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            profile_ids = list(
                session.scalars(select(AgentProfileRecord.id).where(AgentProfileRecord.workspace_id == workspace_id))
            )
            conversation_ids = (
                list(
                    session.scalars(select(ConversationRecord.id).where(ConversationRecord.profile_id.in_(profile_ids)))
                )
                if profile_ids
                else []
            )
            if conversation_ids:
                active = session.scalar(
                    select(RunRecord).where(
                        RunRecord.conversation_id.in_(conversation_ids),
                        RunRecord.status.in_(ACTIVE_STATUSES),
                    )
                )
                if active is not None:
                    raise ConflictError("workspace_busy", "该工作区有运行中的会话，请先停止或等待完成")
                session.query(RunEventRecord).filter(RunEventRecord.conversation_id.in_(conversation_ids)).delete(
                    synchronize_session=False
                )
                session.query(A2UIMessageRecord).filter(A2UIMessageRecord.conversation_id.in_(conversation_ids)).delete(
                    synchronize_session=False
                )
                session.query(MessageRecord).filter(MessageRecord.conversation_id.in_(conversation_ids)).delete(
                    synchronize_session=False
                )
                run_ids = list(
                    session.scalars(select(RunRecord.id).where(RunRecord.conversation_id.in_(conversation_ids)))
                )
                if run_ids:
                    session.query(ArtifactRecord).filter(ArtifactRecord.run_id.in_(run_ids)).delete(
                        synchronize_session=False
                    )
                    session.query(RunRecord).filter(RunRecord.id.in_(run_ids)).delete(synchronize_session=False)
                session.query(ConversationRecord).filter(ConversationRecord.id.in_(conversation_ids)).delete(
                    synchronize_session=False
                )
            if profile_ids:
                session.query(ArtifactRecord).filter(ArtifactRecord.profile_id.in_(profile_ids)).delete(
                    synchronize_session=False
                )
                session.query(AgentProfileRecord).filter(AgentProfileRecord.id.in_(profile_ids)).delete(
                    synchronize_session=False
                )
            session.delete(workspace)

        if delete_agent_home:
            agent_root = (self.data_dir / "agents").resolve()
            for profile_id in profile_ids:
                home = (agent_root / profile_id).resolve()
                if agent_root in home.parents and home.is_dir():
                    shutil.rmtree(home)
