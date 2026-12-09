from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from db_models import (
    A2UIMessageRecord,
    ApprovalRecord,
    ArtifactRecord,
    ConversationRecord,
    ExpertRecord,
    LegacyProfileExpertMapRecord,
    LegacyProfileRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
    WorkspaceRecord,
    WorkspaceRetentionRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
    new_id,
)
from domain.execution import ACTIVE_STATUSES
from errors import ConflictError, NotFoundError, ValidationError, WorkbenchError
from runtime_homes import RuntimeHomeError, register_new_runtime_home
from store import (
    DEFAULT_WORKSPACE_AGENT_NAME,
    DEFAULT_WORKSPACE_AGENT_PROMPT,
    ensure_workspace_runtime_config,
)


@dataclass(frozen=True)
class RuntimeHome:
    runtime_id: str
    runtime_home: str


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path.resolve()


def create_legacy_default_profile(
    session: Session,
    workspace: WorkspaceRecord,
    data_dir: Path,
    model: str,
) -> LegacyProfileRecord:
    """为新 Workspace 建立冻结的旧 default Profile 记录与 WRC 过渡镜像。"""
    legacy_profile_id = new_id()
    legacy_profile = LegacyProfileRecord(
        id=legacy_profile_id,
        workspace_id=workspace.id,
        kind="default",
        name=DEFAULT_WORKSPACE_AGENT_NAME,
        model=model,
        provider_id=None,
        prompt=DEFAULT_WORKSPACE_AGENT_PROMPT,
        agent_home=str(data_dir / "agents" / legacy_profile_id),
    )
    session.add(legacy_profile)
    session.flush()
    private_dir(Path(legacy_profile.agent_home))
    # 过渡镜像：新 Workspace 也必须能解析 default Run；09 删除旧表前保留。
    ensure_workspace_runtime_config(session, legacy_profile, data_dir=data_dir)
    return legacy_profile


class WorkspaceService:
    """Workspace 生命周期与目录归属的应用服务。"""

    def __init__(self, sessions: sessionmaker, data_dir: Path, default_model: str):
        self.sessions = sessions
        self.data_dir = data_dir.resolve()
        self.default_model = default_model

    def list(self, archived: bool = False) -> list[WorkspaceRecord]:
        with self.sessions() as session:
            query = select(WorkspaceRecord)
            query = query.where(
                WorkspaceRecord.archived_at.is_not(None) if archived else WorkspaceRecord.archived_at.is_(None)
            )
            return list(
                session.scalars(
                    query.order_by(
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
                if duplicate.archived_at is not None:
                    raise ConflictError("workspace_archived", f"该目录已归档为工作区「{duplicate.name}」，请先恢复")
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
            legacy_profile = create_legacy_default_profile(session, workspace, self.data_dir, self.default_model)
            legacy_profile_id = legacy_profile.id
            legacy_profile_home = Path(legacy_profile.agent_home)
        try:
            register_new_runtime_home(
                self.data_dir,
                kind="workspace",
                owner_id=workspace.id,
                runtime_id=legacy_profile_id,
                source_home=legacy_profile_home,
            )
        except RuntimeHomeError as exc:
            self._compensate_failed_runtime_home(workspace.id, legacy_profile_id, legacy_profile_home)
            raise WorkbenchError("workspace_runtime_init_failed", "Workspace 运行目录初始化失败", 500) from exc
        return workspace

    def _compensate_failed_runtime_home(
        self,
        workspace_id: str,
        legacy_profile_id: str,
        legacy_profile_home: Path,
    ) -> None:
        """journal/Home 初始化失败时回收同一创建事务已提交的 Workspace 记录。"""
        try:
            with self.sessions.begin() as session:
                session.query(WorkspaceRuntimeConfigRecord).filter(
                    WorkspaceRuntimeConfigRecord.workspace_id == workspace_id
                ).delete(synchronize_session=False)
                legacy_profile = session.get(LegacyProfileRecord, legacy_profile_id)
                if legacy_profile is not None:
                    session.delete(legacy_profile)
                workspace = session.get(WorkspaceRecord, workspace_id)
                if workspace is not None:
                    session.delete(workspace)
        except Exception as exc:  # noqa: BLE001 - 失败补偿必须显式上报，不能静默吞掉�
            raise WorkbenchError(
                "workspace_runtime_init_compensation_failed", "Workspace 运行目录补偿失败", 500
            ) from exc
        agent_root = (self.data_dir / "agents").resolve()
        try:
            if (
                agent_root in legacy_profile_home.resolve().parents
                and legacy_profile_home.exists()
                and not any(legacy_profile_home.iterdir())
            ):
                legacy_profile_home.rmdir()
        except OSError:
            pass

    def update(self, workspace_id: str, name: str | None = None, a2ui_enabled: bool | None = None) -> WorkspaceRecord:
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            if workspace.archived_at is not None:
                raise ConflictError("workspace_archived", "已归档的工作区不能修改，请先恢复")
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
            if workspace.archived_at is not None:
                raise ConflictError("workspace_archived", "已归档的工作区不能切换，请先恢复")
            now = iso_now()
            workspace.last_opened_at = now
            workspace.updated_at = now
            return workspace

    def archive(self, workspace_id: str) -> WorkspaceRecord:
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            if workspace.archived_at is not None:
                return workspace
            active_workspaces = session.scalars(
                select(WorkspaceRecord).where(WorkspaceRecord.archived_at.is_(None))
            ).all()
            if len(active_workspaces) <= 1:
                raise ConflictError("workspace_last_active", "至少保留一个活跃工作区，不能归档最后一个")
            active_run = session.scalar(
                select(RunRecord)
                .join(ConversationRecord, ConversationRecord.id == RunRecord.conversation_id)
                .where(
                    ConversationRecord.workspace_id == workspace_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
            )
            if active_run is not None:
                raise ConflictError("workspace_busy", "该工作区还有运行中的任务，请先停止后再归档")
            now = iso_now()
            workspace.archived_at = now
            workspace.updated_at = now
            return workspace

    def unarchive(self, workspace_id: str) -> WorkspaceRecord:
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            if workspace.archived_at is not None:
                workspace.archived_at = None
                workspace.updated_at = iso_now()
            return workspace

    def runtime_homes_for_workspace(self, workspace_id: str) -> list[RuntimeHome]:
        """返回 Workspace 自己的运行 Home；Expert Home 不属于 Workspace。"""
        self.get(workspace_id)
        with self.sessions() as session:
            config = session.scalar(
                select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.workspace_id == workspace_id)
            )
            if config is None:
                return []
            return [RuntimeHome(runtime_id=config.runtime_id, runtime_home=config.runtime_home)]

    def conversation_ids_for_workspace(self, workspace_id: str) -> list[str]:
        with self.sessions() as session:
            return list(
                session.scalars(
                    select(ConversationRecord.id)
                    .where(ConversationRecord.workspace_id == workspace_id)
                    .order_by(ConversationRecord.created_at)
                )
            )

    def delete_host(
        self,
        workspace_id: str,
        *,
        retain_agent_homes: bool,
        reason: str = "delete_agent_home_false",
    ) -> list[tuple[str, Path]]:
        """移除已归档 Workspace 的 Host 映射；Agent Home 由调用方在成功后删除。"""
        if workspace_id == self.current_id():
            raise ConflictError("workspace_active", "当前工作区不能删除，请先切换到其他工作区")
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
            if workspace.archived_at is None:
                raise ConflictError("workspace_not_archived", "工作区必须先归档，才能永久删除")
            mapped_expert = session.scalar(
                select(ExpertRecord.id)
                .join(LegacyProfileExpertMapRecord, LegacyProfileExpertMapRecord.expert_id == ExpertRecord.id)
                .where(LegacyProfileExpertMapRecord.source_workspace_id == workspace_id)
                .limit(1)
            )
            if mapped_expert is not None:
                # Expert 不是 Workspace 的从属资源；07 尚未提供 Expert 归属迁移，
                # 删除来源 Workspace 会让直属会话失去运行目录，因此先失败关闭。
                raise ConflictError(
                    "workspace_has_experts",
                    "该工作区仍是用户 Expert 的来源归属，暂不能永久删除",
                )
            legacy_profiles = list(
                session.scalars(
                    select(LegacyProfileRecord)
                    .where(LegacyProfileRecord.workspace_id == workspace_id)
                    .order_by(LegacyProfileRecord.created_at)
                )
            )
            conversation_ids = list(
                session.scalars(select(ConversationRecord.id).where(ConversationRecord.workspace_id == workspace_id))
            )
            if conversation_ids:
                active = session.scalar(
                    select(RunRecord).where(
                        RunRecord.conversation_id.in_(conversation_ids),
                        RunRecord.status.in_(ACTIVE_STATUSES),
                    )
                )
                if active is not None:
                    raise ConflictError("workspace_busy", "该工作区仍有未结算 Run，不能删除 Host 映射")
                session.query(ApprovalRecord).filter(ApprovalRecord.conversation_id.in_(conversation_ids)).delete(
                    synchronize_session=False
                )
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
            config = session.scalar(
                select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.workspace_id == workspace_id)
            )
            homes: list[tuple[str, Path]] = []
            home_entries: list[tuple[str, Path]] = []
            if config is not None:
                home_entries.append((config.runtime_id, Path(config.runtime_home)))
            home_entries.extend((item.id, Path(item.agent_home)) for item in legacy_profiles)
            seen_homes: set[Path] = set()
            for runtime_id, home in home_entries:
                if home in seen_homes:
                    continue
                seen_homes.add(home)
                if not home.exists():
                    continue
                homes.append((runtime_id, home))
                if retain_agent_homes:
                    session.add(
                        WorkspaceRetentionRecord(
                            workspace_id=workspace.id,
                            workspace_name=workspace.name,
                            workspace_root=workspace.root_path,
                            legacy_profile_id=runtime_id,
                            agent_home=str(home),
                            reason=reason,
                            detail="删除 Workspace 时保留运行 Home；用户 Workspace 目录不受影响。",
                        )
                    )
            if legacy_profiles:
                session.query(ArtifactRecord).filter(ArtifactRecord.workspace_id == workspace_id).delete(
                    synchronize_session=False
                )
                session.query(LegacyProfileRecord).filter(LegacyProfileRecord.workspace_id == workspace_id).delete(
                    synchronize_session=False
                )
            session.query(WorkspaceRuntimeConfigRecord).filter(
                WorkspaceRuntimeConfigRecord.workspace_id == workspace_id
            ).delete(synchronize_session=False)
            session.delete(workspace)
            return homes

    def record_retention(self, workspace, legacy_profile, reason: str, detail: str) -> WorkspaceRetentionRecord:
        with self.sessions.begin() as session:
            record = WorkspaceRetentionRecord(
                workspace_id=workspace.id,
                workspace_name=workspace.name,
                workspace_root=workspace.root_path,
                legacy_profile_id=legacy_profile.id,
                agent_home=legacy_profile.agent_home,
                reason=reason,
                detail=detail,
            )
            session.add(record)
            session.flush()
            return record

    def _canonical_runtime_home(self, raw_home: str | Path) -> Path | None:
        """只接受三类精确 canonical Home；拒绝数据根、中间目录、尾斜杠与 symlink。"""
        raw = str(raw_home)
        if not raw or raw != raw.rstrip("/\\"):
            return None
        if os.path.normpath(raw) != raw:
            return None
        candidate = Path(raw)
        if not candidate.is_absolute() or any(part in ("", ".", "..") for part in candidate.parts):
            return None
        data_root = self.data_dir.resolve()
        try:
            relative = candidate.relative_to(data_root)
        except ValueError:
            return None
        parts = relative.parts
        if len(parts) == 2 and parts[0] in {"agents", "experts"}:
            owner_id, runtime = parts[1], None
        elif len(parts) == 3 and parts[0] == "workspaces" and parts[2] == "runtime":
            owner_id, runtime = parts[1], parts[2]
        else:
            return None
        if not owner_id or owner_id in {".", ".."}:
            return None
        current = data_root
        try:
            for part in parts:
                current = current / part
                # 任一路径组件是 symlink 时不删除其解析目标，避免绕过数据根边界。
                if current.is_symlink():
                    return None
            if not current.is_dir():
                return None
            resolved = current.resolve()
        except OSError:
            return None
        try:
            resolved.relative_to(data_root)
        except ValueError:
            return None
        if runtime is not None and resolved.parent.name != owner_id:
            return None
        return resolved

    def delete_agent_homes(self, homes: list[tuple[str, str | Path]]) -> list[tuple[str, Path, str]]:
        """仅删除应用数据根内精确 canonical 的 Agents/Workspace/Expert Home。"""
        failed: list[tuple[str, Path, str]] = []
        for runtime_id, home in homes:
            resolved = self._canonical_runtime_home(home)
            if resolved is None:
                continue
            try:
                shutil.rmtree(resolved)
            except OSError as exc:
                failed.append((runtime_id, resolved, str(exc)))
        return failed
