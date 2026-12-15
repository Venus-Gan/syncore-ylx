"""WorkspaceExpert 的持久化生命周期与实例 runtime Home。

实例属于一个 Workspace，引用一个未归档 Expert，固定创建时的 expert_revision；
显式同步同时替换版本和配置基线，Expert 更新不会自动回写实例。runtime_home 位于 Workspace
runtime 的 participants 子目录，只保存执行状态，不创建私有长期记忆。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import desc, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from db_models import (
    AgentInvocationRecord,
    ConversationParticipantRecord,
    ConversationRecord,
    ExecutionSnapshotRecord,
    ExpertRecord,
    RunAttemptRecord,
    RunRecord,
    WorkspaceExpertRecord,
    WorkspaceRecord,
    iso_now,
    new_id,
)
from domain.conversation_composition import filter_composition
from domain.execution import ACTIVE_STATUSES
from domain.run_attempts import ACTIVE_ATTEMPT_STATUSES, ACTIVE_INVOCATION_STATUSES
from errors import ConflictError, NotFoundError, WorkbenchError
from runtime_homes import (
    RuntimeHomeError,
    ensure_private_dir_within,
    pending_runtime_quarantines,
    workspace_expert_runtime_home,
)

logger = logging.getLogger("syncore.workbench.workspace_experts")

# Windows 上目录可能被运行中的 SQLite 或杀毒扫描短暂占用；重命名前做有限等待。
# 默认 Windows 30s、其他平台 1s，可用 SYNCORE_DELETE_RETRY_SECONDS 覆盖；仍失败则返回可重试 409。
_RENAME_RETRY_SECONDS = float(os.environ.get("SYNCORE_DELETE_RETRY_SECONDS") or ("30" if os.name == "nt" else "1"))
_RENAME_RETRY_INTERVAL = 0.05


def _pin_config(instance: WorkspaceExpertRecord, expert: ExpertRecord) -> None:
    """同一行读取定义、同一事务保存版本与基线；覆盖永远独立存储。"""
    instance.expert_revision = expert.runtime_revision
    instance.pinned_config = {
        "prompt": expert.prompt,
        "model": expert.model,
        "provider_id": expert.provider_id,
        "thinking": expert.thinking,
        "reasoning_level": expert.reasoning_level,
    }


class WorkspaceExpertService:
    """WorkspaceExpert 生命周期写侧；覆盖校验由应用层完成。"""

    def __init__(self, sessions: sessionmaker, data_dir: Path):
        self.sessions = sessions
        self.data_dir = data_dir.resolve()

    def cleanup_pending(self) -> None:
        """重试应用上次退出前未完成的删除清理；失败目录继续留待下次。"""

        for quarantine in pending_runtime_quarantines(self.data_dir, kind="workspace_expert"):
            self._remove_quarantine(quarantine)

    def _workspace(self, session, workspace_id: str) -> WorkspaceRecord:
        workspace = session.get(WorkspaceRecord, workspace_id)
        if workspace is None:
            raise NotFoundError("workspace_not_found", "Workspace 不存在")
        return workspace

    def _expert(self, session, expert_id: str) -> ExpertRecord:
        expert = session.get(ExpertRecord, expert_id)
        if expert is None:
            raise NotFoundError("expert_not_found", "Expert 不存在")
        return expert

    def _instance(self, session, workspace_expert_id: str) -> WorkspaceExpertRecord:
        instance = session.get(WorkspaceExpertRecord, workspace_expert_id)
        if instance is None:
            raise NotFoundError("workspace_expert_not_found", "WorkspaceExpert 不存在")
        return instance

    @staticmethod
    def _require_active_workspace(workspace: WorkspaceRecord) -> None:
        if workspace.archived_at is not None:
            raise ConflictError("workspace_archived", "已归档的 Workspace 不能变更专家实例")

    @staticmethod
    def _require_active_expert(expert: ExpertRecord) -> None:
        if expert.archived_at is not None:
            raise ConflictError("expert_archived", "已归档的 Expert 不能加入 Workspace")

    @staticmethod
    def _require_unarchived(instance: WorkspaceExpertRecord) -> None:
        if instance.archived_at is not None:
            raise ConflictError("workspace_expert_archived", "已归档的 WorkspaceExpert 不能再变更")

    @staticmethod
    def _require_workspace_idle(
        session,
        workspace_id: str,
        workspace_expert_id: str | None = None,
    ) -> None:
        """实例所属 Workspace 有未结算 Run 或持久活动身份时，配置变更必须停止。"""

        active = session.scalar(
            select(RunRecord.id)
            .join(ConversationRecord, ConversationRecord.id == RunRecord.conversation_id)
            .where(
                ConversationRecord.workspace_id == workspace_id,
                RunRecord.status.in_(ACTIVE_STATUSES),
            )
            .limit(1)
        )
        if active is None and workspace_expert_id is not None:
            # Run 的兼容状态可能滞后；活动 Attempt 与 Invocation 才是可持久复核的占用事实。
            active = session.scalar(
                select(RunAttemptRecord.id)
                .join(
                    ExecutionSnapshotRecord,
                    ExecutionSnapshotRecord.id == RunAttemptRecord.execution_snapshot_id,
                )
                .where(
                    ExecutionSnapshotRecord.scope_kind == "workspace_expert",
                    ExecutionSnapshotRecord.scope_id == workspace_expert_id,
                    RunAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
                )
                .limit(1)
            )
        if active is None and workspace_expert_id is not None:
            active = session.scalar(
                select(AgentInvocationRecord.id)
                .where(
                    AgentInvocationRecord.workspace_expert_id == workspace_expert_id,
                    AgentInvocationRecord.status.in_(ACTIVE_INVOCATION_STATUSES),
                )
                .limit(1)
            )
        if active is not None:
            raise ConflictError(
                "workspace_expert_busy",
                "该 Workspace 或 WorkspaceExpert 仍有活动执行，不能变更专家实例",
            )

    def list(self, workspace_id: str, archived: bool = False) -> list[WorkspaceExpertRecord]:
        with self.sessions() as session:
            self._workspace(session, workspace_id)
            query = select(WorkspaceExpertRecord).where(WorkspaceExpertRecord.workspace_id == workspace_id)
            query = query.where(
                WorkspaceExpertRecord.archived_at.is_not(None)
                if archived
                else WorkspaceExpertRecord.archived_at.is_(None)
            )
            return list(
                session.scalars(
                    query.order_by(
                        desc(WorkspaceExpertRecord.updated_at),
                        WorkspaceExpertRecord.created_at,
                    )
                )
            )

    def get(self, workspace_expert_id: str) -> WorkspaceExpertRecord:
        with self.sessions() as session:
            return self._instance(session, workspace_expert_id)

    def create(
        self,
        *,
        workspace_id: str,
        expert_id: str,
        config_overrides: dict[str, Any],
    ) -> WorkspaceExpertRecord:
        instance_id = new_id()
        home = workspace_expert_runtime_home(self.data_dir, workspace_id, instance_id)
        try:
            with self.sessions.begin() as session:
                workspace = self._workspace(session, workspace_id)
                self._require_active_workspace(workspace)
                expert = self._expert(session, expert_id)
                self._require_active_expert(expert)
                duplicate = session.scalar(
                    select(WorkspaceExpertRecord.id).where(
                        WorkspaceExpertRecord.workspace_id == workspace_id,
                        WorkspaceExpertRecord.expert_id == expert_id,
                        WorkspaceExpertRecord.archived_at.is_(None),
                    )
                )
                if duplicate is not None:
                    raise ConflictError(
                        "workspace_expert_exists",
                        "该 Expert 已在此 Workspace 中处于活跃状态",
                    )
                ensure_private_dir_within(home, self.data_dir, create=True)
                now = iso_now()
                instance = WorkspaceExpertRecord(
                    id=instance_id,
                    workspace_id=workspace_id,
                    expert_id=expert_id,
                    config_overrides=dict(config_overrides),
                    runtime_home=str(home),
                    archived_at=None,
                    created_at=now,
                    updated_at=now,
                )
                _pin_config(instance, expert)
                session.add(instance)
                session.flush()
                record = instance
        except IntegrityError as exc:
            self._remove_runtime_home(workspace_id, instance_id)
            raise ConflictError(
                "workspace_expert_exists",
                "该 Expert 已在此 Workspace 中处于活跃状态",
            ) from exc
        except Exception:
            self._remove_runtime_home(workspace_id, instance_id)
            raise
        return record

    def update_config(
        self,
        workspace_expert_id: str,
        config_overrides: dict[str, Any],
    ) -> tuple[WorkspaceExpertRecord, bool]:
        with self.sessions.begin() as session:
            instance = self._instance(session, workspace_expert_id)
            self._require_unarchived(instance)
            workspace = self._workspace(session, instance.workspace_id)
            self._require_active_workspace(workspace)
            self._require_workspace_idle(session, instance.workspace_id, workspace_expert_id)
            if instance.config_overrides == config_overrides:
                return instance, False
            instance.config_overrides = dict(config_overrides)
            instance.updated_at = iso_now()
            return instance, True

    def sync(self, workspace_expert_id: str) -> tuple[WorkspaceExpertRecord, bool]:
        with self.sessions.begin() as session:
            # SQLite 默认在首条 DML 才开启事务。先取得写锁再读，避免并发旧读后写导致版本倒退。
            session.execute(text("BEGIN IMMEDIATE"))
            instance = self._instance(session, workspace_expert_id)
            self._require_unarchived(instance)
            workspace = self._workspace(session, instance.workspace_id)
            self._require_active_workspace(workspace)
            self._require_workspace_idle(session, instance.workspace_id, workspace_expert_id)
            expert = self._expert(session, instance.expert_id)
            self._require_active_expert(expert)
            if expert.runtime_revision > instance.expert_revision or (
                expert.runtime_revision == instance.expert_revision and instance.pinned_config is None
            ):
                _pin_config(instance, expert)
                instance.updated_at = iso_now()
                return instance, True
            return instance, False

    def archive(self, workspace_expert_id: str) -> tuple[WorkspaceExpertRecord, bool]:
        with self.sessions.begin() as session:
            instance = self._instance(session, workspace_expert_id)
            if instance.archived_at is not None:
                return instance, False
            self._require_workspace_idle(session, instance.workspace_id, workspace_expert_id)
            now = iso_now()
            instance.archived_at = now
            instance.updated_at = now
            self._clear_instance_compositions(session, workspace_expert_id)
            return instance, True

    def delete(self, workspace_expert_id: str) -> None:
        """先隔离 runtime，再提交数据库删除；事务失败时把隔离目录恢复原位。"""

        home: Path | None = None
        quarantine: Path | None = None
        try:
            with self.sessions.begin() as session:
                instance = self._instance(session, workspace_expert_id)
                if instance.archived_at is None:
                    raise ConflictError(
                        "workspace_expert_not_archived",
                        "WorkspaceExpert 必须先归档，才能永久删除",
                    )
                self._require_workspace_idle(session, instance.workspace_id, workspace_expert_id)
                home = workspace_expert_runtime_home(
                    self.data_dir,
                    instance.workspace_id,
                    workspace_expert_id,
                )
                self._clear_instance_compositions(session, workspace_expert_id)
                self._delete_participations(session, workspace_expert_id)
                quarantine = self._quarantine_runtime_home(home, workspace_expert_id)
                self._delete_row(session, instance)
        except Exception:
            if quarantine is not None and home is not None:
                self._restore_quarantine(quarantine, home)
            raise
        if quarantine is not None:
            self._remove_quarantine(quarantine)

    @staticmethod
    def _delete_row(session, instance: WorkspaceExpertRecord) -> None:
        session.delete(instance)

    def _quarantine_runtime_home(self, home: Path, workspace_expert_id: str) -> Path | None:
        if home.is_symlink():
            raise WorkbenchError(
                "workspace_expert_runtime_invalid",
                "WorkspaceExpert runtime 目录不能是符号链接",
                500,
            )
        if not home.exists():
            return None
        ensure_private_dir_within(home, self.data_dir, create=False)
        quarantine = home.with_name(f".deleting-{workspace_expert_id}-{uuid.uuid4().hex}")
        # Windows 在文件仍被其它句柄占用时重命名会抛 WinError 32。先短暂重试，
        # 仍失败则明确返回 409（可重试），不把已提交的删除伪装成成功或 500。
        deadline = time.monotonic() + _RENAME_RETRY_SECONDS
        while True:
            try:
                os.replace(home, quarantine)
                return quarantine
            except PermissionError as exc:
                if time.monotonic() >= deadline:
                    logger.warning(
                        "workspace expert runtime delete blocked",
                        extra={
                            "event": "workspace_expert.runtime_busy",
                            "context": {
                                "workspace_expert_id": workspace_expert_id,
                                "home": str(home),
                                "error": str(exc),
                            },
                        },
                    )
                    raise WorkbenchError(
                        "workspace_expert_runtime_busy",
                        f"WorkspaceExpert runtime 目录仍被占用，未执行删除；请稍后重试: {exc}",
                        409,
                    ) from exc
                time.sleep(_RENAME_RETRY_INTERVAL)
            except (OSError, RuntimeHomeError) as exc:
                raise WorkbenchError(
                    "workspace_expert_runtime_quarantine_failed",
                    "WorkspaceExpert runtime 目录隔离失败，未执行删除",
                    500,
                ) from exc

    def _restore_quarantine(self, quarantine: Path, home: Path) -> None:
        if not quarantine.exists():
            return
        try:
            if home.exists():
                raise OSError("runtime Home 已被其他路径占用")
            os.replace(quarantine, home)
        except OSError as exc:
            raise WorkbenchError(
                "workspace_expert_runtime_restore_failed",
                "WorkspaceExpert 删除失败且 runtime 目录未能恢复",
                500,
            ) from exc

    def _remove_quarantine(self, quarantine: Path) -> None:
        if not quarantine.exists():
            return
        try:
            ensure_private_dir_within(quarantine, self.data_dir, create=False)
            shutil.rmtree(quarantine)
            with contextlib.suppress(OSError):
                quarantine.parent.rmdir()
        except (OSError, RuntimeHomeError) as exc:
            # 数据库删除已提交，隔离目录保留但不再参与运行；记录可重试清理路径。
            logger.warning(
                "workspace expert runtime quarantine retained",
                extra={
                    "event": "workspace_expert.runtime_quarantine_retained",
                    "context": {
                        "workspace_expert_id": quarantine.name,
                        "path": str(quarantine),
                    },
                },
            )
            logger.debug("workspace expert runtime cleanup failed", exc_info=exc)

    @staticmethod
    def _clear_instance_compositions(session, workspace_expert_id: str) -> None:
        """实例归档/删除后从所有下一轮草稿中移除，不删除历史参与关系。"""

        tables = set(inspect(session.connection()).get_table_names())
        if "conversation_participants" not in tables:
            return
        columns = {item["name"] for item in inspect(session.connection()).get_columns("conversations")}
        if "next_composition" not in columns:
            return
        conversation_ids = list(
            session.scalars(
                select(ConversationParticipantRecord.conversation_id).where(
                    ConversationParticipantRecord.workspace_expert_id == workspace_expert_id
                )
            )
        )
        if not conversation_ids:
            return
        for conversation in session.scalars(
            select(ConversationRecord).where(ConversationRecord.id.in_(conversation_ids))
        ):
            allowed = set(
                session.scalars(
                    select(ConversationParticipantRecord.workspace_expert_id).where(
                        ConversationParticipantRecord.conversation_id == conversation.id
                    )
                )
            )
            allowed.discard(workspace_expert_id)
            raw = session.execute(
                text("SELECT next_composition FROM conversations WHERE id = :id"),
                {"id": conversation.id},
            ).scalar()
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except json.JSONDecodeError:
                    raw = None
            updated = filter_composition(raw, allowed)
            if updated != raw:
                session.execute(
                    text("UPDATE conversations SET next_composition = :value WHERE id = :id"),
                    {
                        "id": conversation.id,
                        "value": json.dumps(updated) if updated is not None else None,
                    },
                )
                conversation.updated_at = iso_now()

    @staticmethod
    def _delete_participations(session, workspace_expert_id: str) -> None:
        tables = set(inspect(session.connection()).get_table_names())
        if "conversation_participants" in tables:
            session.execute(
                text("DELETE FROM conversation_participants WHERE workspace_expert_id = :workspace_expert_id"),
                {"workspace_expert_id": workspace_expert_id},
            )

    def _remove_runtime_home(self, workspace_id: str, workspace_expert_id: str) -> None:
        home = workspace_expert_runtime_home(self.data_dir, workspace_id, workspace_expert_id)
        if home.is_symlink():
            raise WorkbenchError(
                "workspace_expert_runtime_invalid",
                "WorkspaceExpert runtime 目录不能是符号链接",
                500,
            )
        if not home.exists():
            return
        try:
            ensure_private_dir_within(home, self.data_dir, create=False)
            shutil.rmtree(home)
            with contextlib.suppress(OSError):
                home.parent.rmdir()
        except (OSError, RuntimeHomeError) as exc:
            raise WorkbenchError(
                "workspace_expert_runtime_delete_failed",
                "WorkspaceExpert runtime 目录清理失败",
                500,
            ) from exc
