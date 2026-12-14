"""用户 Expert 的创建、归档与 Home 生命周期。

Expert 是独立资源：source_workspace_id 只记录稳定来源，working_root 由来源
Workspace 派生且不允许客户端直接写入；每个 Expert 拥有 data/experts/<id> 私有
Home，创建失败时补偿数据库行，避免留下不可解析的运行身份。
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import uuid
from pathlib import Path

from sqlalchemy import or_, select, update
from sqlalchemy.orm import sessionmaker

from db_models import (
    A2UIMessageRecord,
    AgentInvocationRecord,
    ApprovalRecord,
    ArtifactRecord,
    ConversationParticipantRecord,
    ConversationRecord,
    ExecutionSnapshotRecord,
    ExpertRecord,
    MemoryCommitRecord,
    MessageRecord,
    RunAttemptRecord,
    RunEventRecord,
    RunRecord,
    ShellApprovalRecord,
    WorkspaceExpertRecord,
    WorkspaceRecord,
    iso_now,
    new_id,
)
from errors import ConflictError, NotFoundError, WorkbenchError
from persistence.repositories.run import RunRepository
from runtime_homes import (
    RuntimeHomeError,
    ensure_private_dir_within,
    expert_runtime_home,
    pending_runtime_quarantines,
    register_new_runtime_home,
)

logger = logging.getLogger("syncore.workbench.experts")


class ExpertService:
    """Expert 定义与 Home 的写侧生命周期；Provider 绑定由应用层校验。"""

    def __init__(self, sessions: sessionmaker, data_dir: Path, default_model: str):
        self.sessions = sessions
        self.data_dir = data_dir.resolve()
        self.default_model = default_model
        self._runs = RunRepository()

    def cleanup_pending(self) -> None:
        """重试应用上次退出前未完成的 Expert Home 清理。"""

        for quarantine in pending_runtime_quarantines(self.data_dir, kind="expert"):
            self._remove_quarantine(quarantine)

    def _source_workspace(self, session, source_workspace_id: str | None) -> WorkspaceRecord:
        if source_workspace_id:
            workspace = session.get(WorkspaceRecord, source_workspace_id)
            if workspace is None:
                raise NotFoundError("workspace_not_found", "Workspace 不存在")
        else:
            workspace = session.scalar(
                select(WorkspaceRecord)
                .where(WorkspaceRecord.archived_at.is_(None))
                .order_by(WorkspaceRecord.last_opened_at.desc(), WorkspaceRecord.created_at)
                .limit(1)
            )
            if workspace is None:
                raise NotFoundError("workspace_not_found", "当前没有可用 Workspace")
        if workspace.archived_at is not None:
            raise ConflictError("workspace_archived", "已归档的 Workspace 不能作为 Expert 来源")
        return workspace

    def create(
        self,
        *,
        name: str,
        description: str | None,
        prompt: str,
        provider_id: str | None,
        model: str | None,
        thinking: bool | None,
        reasoning_level: str | None,
        source_workspace_id: str | None,
    ) -> ExpertRecord:
        expert_id = new_id()
        home = expert_runtime_home(self.data_dir, expert_id)
        now = iso_now()
        with self.sessions.begin() as session:
            workspace = self._source_workspace(session, source_workspace_id)
            expert = ExpertRecord(
                id=expert_id,
                kind="custom",
                name=name.strip(),
                description=description,
                prompt=prompt,
                provider_id=provider_id,
                model=(model or self.default_model).strip(),
                thinking=thinking,
                reasoning_level=reasoning_level,
                runtime_revision=1,
                agent_home=str(home),
                source_workspace_id=workspace.id,
                working_root=workspace.root_path,
                archived_at=None,
                created_at=now,
                updated_at=now,
            )
            session.add(expert)
            session.flush()
        try:
            register_new_runtime_home(
                self.data_dir,
                kind="expert",
                owner_id=expert_id,
                runtime_id=expert_id,
                source_home=home,
            )
        except RuntimeHomeError as exc:
            self._compensate_failed_home(expert_id, home)
            raise WorkbenchError("expert_runtime_init_failed", "Expert 运行目录初始化失败", 500) from exc
        return expert

    def _compensate_failed_home(self, expert_id: str, home: Path) -> None:
        """Home 注册失败时删除同一创建事务已提交的 Expert 行与残留目录。"""
        try:
            with self.sessions.begin() as session:
                record = session.get(ExpertRecord, expert_id)
                if record is not None:
                    session.delete(record)
        except Exception as exc:  # noqa: BLE001 - 补偿失败必须显式上报，不能静默吞掉。
            raise WorkbenchError("expert_runtime_init_compensation_failed", "Expert 创建补偿失败", 500) from exc
        with contextlib.suppress(OSError):
            if home.exists() and not any(home.iterdir()):
                shutil.rmtree(home, ignore_errors=True)
            with contextlib.suppress(OSError):
                home.parent.rmdir()

    def archive(self, expert_id: str) -> ExpertRecord:
        with self.sessions.begin() as session:
            expert = session.get(ExpertRecord, expert_id)
            if expert is None:
                raise NotFoundError("expert_not_found", "Expert 不存在")
            if expert.archived_at is not None:
                return expert
            if self._runs.has_active_for_expert(session, expert_id):
                raise ConflictError("expert_busy", "Expert 仍有活动 Run，不能归档")
            now = iso_now()
            expert.archived_at = now
            expert.updated_at = now
            return expert

    def unarchive(self, expert_id: str) -> ExpertRecord:
        with self.sessions.begin() as session:
            expert = session.get(ExpertRecord, expert_id)
            if expert is None:
                raise NotFoundError("expert_not_found", "Expert 不存在")
            if expert.archived_at is not None:
                expert.archived_at = None
                expert.updated_at = iso_now()
            return expert

    def delete(self, expert_id: str, *, confirm: bool) -> None:
        """永久删除已归档且无引用的 Expert 直属状态；Workspace 与用户文件保留。"""
        if not confirm:
            raise WorkbenchError(
                "expert_delete_confirmation_required",
                "删除 Expert 需要显式 confirm=true",
                422,
            )
        home = expert_runtime_home(self.data_dir, expert_id)
        quarantine: Path | None = None
        try:
            with self.sessions.begin() as session:
                expert = session.get(ExpertRecord, expert_id)
                if expert is None:
                    raise NotFoundError("expert_not_found", "Expert 不存在")
                if expert.archived_at is None:
                    raise ConflictError("expert_not_archived", "Expert 必须先归档，才能永久删除")
                if self._runs.has_active_for_expert(session, expert_id):
                    raise ConflictError("expert_busy", "Expert 仍有活动 Run，不能永久删除")
                referenced = session.scalar(
                    select(WorkspaceExpertRecord.id).where(WorkspaceExpertRecord.expert_id == expert_id).limit(1)
                )
                if referenced is not None:
                    raise ConflictError(
                        "expert_in_use",
                        "Expert 仍被 WorkspaceExpert 引用；请先归档并删除这些实例",
                    )

                conversation_ids = list(
                    session.scalars(
                        select(ConversationRecord.id).where(ConversationRecord.expert_owner_id == expert_id)
                    )
                )
                run_ids = (
                    list(session.scalars(select(RunRecord.id).where(RunRecord.conversation_id.in_(conversation_ids))))
                    if conversation_ids
                    else []
                )
                attempt_ids = (
                    list(session.scalars(select(RunAttemptRecord.id).where(RunAttemptRecord.run_id.in_(run_ids))))
                    if run_ids
                    else []
                )

                # Workspace/WorkspaceExpert 共享记忆可能复制自该 Expert；保留副本，
                # 只解除来源指针，避免删除直属事实后留下悬挂关联。
                if conversation_ids or run_ids or attempt_ids:
                    session.execute(
                        update(MemoryCommitRecord)
                        .where(
                            or_(
                                MemoryCommitRecord.source_conversation_id.in_(conversation_ids),
                                MemoryCommitRecord.source_run_id.in_(run_ids),
                                MemoryCommitRecord.source_attempt_id.in_(attempt_ids),
                            )
                        )
                        .values(
                            source_conversation_id=None,
                            source_run_id=None,
                            source_attempt_id=None,
                        )
                    )

                if conversation_ids:
                    session.query(ShellApprovalRecord).filter(
                        ShellApprovalRecord.conversation_id.in_(conversation_ids)
                    ).delete(synchronize_session=False)
                    session.query(ApprovalRecord).filter(ApprovalRecord.conversation_id.in_(conversation_ids)).delete(
                        synchronize_session=False
                    )
                    session.query(RunEventRecord).filter(RunEventRecord.conversation_id.in_(conversation_ids)).delete(
                        synchronize_session=False
                    )
                    session.query(A2UIMessageRecord).filter(
                        A2UIMessageRecord.conversation_id.in_(conversation_ids)
                    ).delete(synchronize_session=False)
                    session.query(MessageRecord).filter(MessageRecord.conversation_id.in_(conversation_ids)).delete(
                        synchronize_session=False
                    )
                    session.query(ConversationParticipantRecord).filter(
                        ConversationParticipantRecord.conversation_id.in_(conversation_ids)
                    ).delete(synchronize_session=False)
                if run_ids:
                    session.query(ArtifactRecord).filter(
                        or_(
                            ArtifactRecord.expert_owner_id == expert_id,
                            ArtifactRecord.run_id.in_(run_ids),
                        )
                    ).delete(synchronize_session=False)
                    session.query(AgentInvocationRecord).filter(AgentInvocationRecord.run_id.in_(run_ids)).delete(
                        synchronize_session=False
                    )
                    session.query(RunAttemptRecord).filter(RunAttemptRecord.run_id.in_(run_ids)).delete(
                        synchronize_session=False
                    )
                    session.query(ExecutionSnapshotRecord).filter(ExecutionSnapshotRecord.run_id.in_(run_ids)).delete(
                        synchronize_session=False
                    )
                    session.query(RunRecord).filter(RunRecord.id.in_(run_ids)).delete(synchronize_session=False)
                if conversation_ids:
                    session.query(ConversationRecord).filter(ConversationRecord.id.in_(conversation_ids)).delete(
                        synchronize_session=False
                    )
                session.query(MemoryCommitRecord).filter(
                    MemoryCommitRecord.owner_kind == "expert",
                    MemoryCommitRecord.owner_id == expert_id,
                ).delete(synchronize_session=False)

                quarantine = self._quarantine_home(home, expert_id)
                session.delete(expert)
        except Exception:
            if quarantine is not None:
                self._restore_quarantine(quarantine, home)
            raise
        if quarantine is not None:
            self._remove_quarantine(quarantine)

    def _quarantine_home(self, home: Path, expert_id: str) -> Path | None:
        if home.is_symlink():
            raise WorkbenchError("expert_home_invalid", "Expert Home 不能是符号链接", 500)
        if not home.exists():
            return None
        try:
            ensure_private_dir_within(home, self.data_dir, create=False)
            quarantine = home.with_name(f".deleting-{expert_id}-{uuid.uuid4().hex}")
            os.replace(home, quarantine)
            return quarantine
        except (OSError, RuntimeHomeError) as exc:
            raise WorkbenchError(
                "expert_home_quarantine_failed",
                "Expert Home 隔离失败，未执行删除",
                500,
            ) from exc

    def _restore_quarantine(self, quarantine: Path, home: Path) -> None:
        if not quarantine.exists():
            return
        try:
            if home.exists():
                raise OSError("Expert Home 已被其他路径占用")
            os.replace(quarantine, home)
        except OSError as exc:
            raise WorkbenchError(
                "expert_home_restore_failed",
                "Expert 删除失败且 Home 未能恢复",
                500,
            ) from exc

    def _remove_quarantine(self, quarantine: Path) -> None:
        if not quarantine.exists():
            return
        try:
            ensure_private_dir_within(quarantine, self.data_dir, create=False)
            shutil.rmtree(quarantine)
        except (OSError, RuntimeHomeError) as exc:
            logger.warning(
                "expert home quarantine retained",
                extra={
                    "event": "expert.home_quarantine_retained",
                    "context": {"path": str(quarantine)},
                },
            )
            logger.debug("expert home cleanup failed", exc_info=exc)
