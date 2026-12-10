"""用户 Expert 的创建、归档与 Home 生命周期。

Expert 是独立资源：source_workspace_id 只记录稳定来源，working_root 由来源
Workspace 派生且不允许客户端直接写入；每个 Expert 拥有 data/experts/<id> 私有
Home，创建失败时补偿数据库行，避免留下不可解析的运行身份。
"""

from __future__ import annotations

import contextlib
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from db_models import ConversationRecord, ExpertRecord, RunRecord, WorkspaceRecord, iso_now, new_id
from domain.execution import ACTIVE_STATUSES
from errors import ConflictError, NotFoundError, WorkbenchError
from runtime_homes import RuntimeHomeError, expert_runtime_home, register_new_runtime_home


class ExpertService:
    """Expert 定义与 Home 的写侧生命周期；Provider 绑定由应用层校验。"""

    def __init__(self, sessions: sessionmaker, data_dir: Path, default_model: str):
        self.sessions = sessions
        self.data_dir = data_dir.resolve()
        self.default_model = default_model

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
            active = session.scalar(
                select(RunRecord.id)
                .join(ConversationRecord, ConversationRecord.id == RunRecord.conversation_id)
                .where(
                    ConversationRecord.expert_owner_id == expert_id,
                    RunRecord.status.in_(ACTIVE_STATUSES),
                )
                .limit(1)
            )
            if active is not None:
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
