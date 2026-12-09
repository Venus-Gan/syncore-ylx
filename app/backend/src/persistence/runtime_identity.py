"""运行身份解析：default 由 WorkspaceRuntimeConfig 解释，用户 Expert 由 experts 解释。

Run 恢复和 Artifact 下载只依赖本模块；冻结的旧 agent_profiles 仅用于迁移期
默认运行配置补建，不能再次成为运行身份事实源。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from db_models import (
    ExpertRecord,
    WorkspaceRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
    new_id,
)
from errors import WorkbenchError
from runtime_homes import ensure_private_dir, workspace_runtime_home


@dataclass(frozen=True)
class RuntimeIdentity:
    runtime_id: str
    kind: str
    workspace_id: str
    workspace: str
    agent_home: str
    name: str
    prompt: str
    model: str
    provider_id: str | None
    thinking: bool | None
    reasoning_level: str | None
    runtime_revision: int
    a2ui_enabled: bool

    @property
    def id(self) -> str:
        return self.runtime_id


def _workspace(session: Session, workspace_id: str) -> WorkspaceRecord:
    workspace = session.get(WorkspaceRecord, workspace_id)
    if workspace is None:
        raise WorkbenchError("runtime_workspace_not_found", "运行身份缺少有效 Workspace", 500)
    return workspace


def _workspace_identity(
    session: Session,
    config: WorkspaceRuntimeConfigRecord,
) -> RuntimeIdentity:
    workspace = _workspace(session, config.workspace_id)
    return RuntimeIdentity(
        runtime_id=config.runtime_id,
        kind="workspace",
        workspace_id=workspace.id,
        workspace=workspace.root_path,
        agent_home=config.runtime_home,
        name=config.name,
        prompt=config.prompt,
        model=config.model,
        provider_id=config.provider_id,
        thinking=config.thinking,
        reasoning_level=config.reasoning_level,
        runtime_revision=config.runtime_revision or 1,
        a2ui_enabled=bool(workspace.a2ui_enabled),
    )


def _expert_identity(
    session: Session,
    expert: ExpertRecord,
    *,
    workspace_id: str | None,
) -> RuntimeIdentity:
    resolved_workspace_id = expert.source_workspace_id or workspace_id
    workspace = _workspace(session, resolved_workspace_id) if resolved_workspace_id else None
    working_root = expert.working_root or (workspace.root_path if workspace is not None else None)
    if workspace is None and not working_root:
        raise WorkbenchError("runtime_workspace_not_found", "用户 Expert 缺少稳定的 Workspace/工作根", 500)
    return RuntimeIdentity(
        runtime_id=expert.id,
        kind="expert",
        workspace_id=workspace.id if workspace is not None else (resolved_workspace_id or ""),
        workspace=working_root or "",
        agent_home=expert.agent_home,
        name=expert.name,
        prompt=expert.prompt,
        model=expert.model,
        provider_id=expert.provider_id,
        thinking=expert.thinking,
        reasoning_level=expert.reasoning_level,
        runtime_revision=expert.runtime_revision or 1,
        a2ui_enabled=bool(workspace.a2ui_enabled) if workspace is not None else True,
    )


def resolve_runtime_identity(
    session: Session,
    runtime_id: str,
    *,
    workspace_id: str | None = None,
) -> RuntimeIdentity:
    """按新表解析 default/Expert 运行身份；找不到时失败关闭。"""
    if not runtime_id:
        raise WorkbenchError("runtime_not_found", "Run 缺少运行身份", 404)
    config = session.scalar(
        select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.runtime_id == runtime_id)
    )
    if config is not None:
        return _workspace_identity(session, config)
    expert = session.get(ExpertRecord, runtime_id)
    if expert is not None:
        return _expert_identity(session, expert, workspace_id=workspace_id)
    raise WorkbenchError("runtime_not_found", "Run 的运行身份不存在", 404)


def find_workspace_runtime_config(
    session: Session,
    workspace_id: str,
) -> WorkspaceRuntimeConfigRecord | None:
    return session.scalar(
        select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.workspace_id == workspace_id)
    )


def ensure_workspace_runtime_config(
    session: Session,
    workspace: WorkspaceRecord,
    *,
    data_dir: Path,
    name: str,
    model: str,
    prompt: str,
) -> WorkspaceRuntimeConfigRecord:
    """为尚无 WRC 的 Workspace 建立默认执行配置并创建受控运行 Home。

    09 之后 WRC 是普通 Workspace 的唯一运行身份，不再创建或镜像旧 Profile。
    """
    existing = find_workspace_runtime_config(session, workspace.id)
    if existing is not None:
        return existing
    runtime_home = workspace_runtime_home(data_dir, workspace.id)
    ensure_private_dir(runtime_home)
    now = iso_now()
    runtime_id = new_id()
    config = WorkspaceRuntimeConfigRecord(
        id=runtime_id,
        workspace_id=workspace.id,
        runtime_id=runtime_id,
        name=name,
        model=model,
        prompt=prompt,
        provider_id=None,
        thinking=None,
        reasoning_level=None,
        runtime_revision=1,
        runtime_home=str(runtime_home),
        created_at=now,
        updated_at=now,
    )
    session.add(config)
    session.flush()
    return config
