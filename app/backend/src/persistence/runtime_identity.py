"""运行身份解析：default 由 WorkspaceRuntimeConfig 解释，用户 Expert 由 experts 解释。

Run 恢复和 Artifact 下载只依赖本模块；旧 AgentProfile 仍服务于 07 前的 HTTP
DTO/Profile 写路径，不能再次成为运行身份事实源。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from db_models import (
    ExpertRecord,
    LegacyProfileExpertMapRecord,
    WorkspaceRecord,
    WorkspaceRuntimeConfigRecord,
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
    resolved_workspace_id = workspace_id
    if resolved_workspace_id is None:
        mapping = session.scalar(
            select(LegacyProfileExpertMapRecord)
            .where(LegacyProfileExpertMapRecord.expert_id == expert.id)
            .order_by(LegacyProfileExpertMapRecord.created_at)
        )
        resolved_workspace_id = mapping.source_workspace_id if mapping is not None else None
    if resolved_workspace_id is None:
        raise WorkbenchError("runtime_workspace_not_found", "用户 Expert 缺少有效 Workspace 归属", 500)
    workspace = _workspace(session, resolved_workspace_id)
    return RuntimeIdentity(
        runtime_id=expert.id,
        kind="expert",
        workspace_id=workspace.id,
        workspace=workspace.root_path,
        agent_home=expert.agent_home,
        name=expert.name,
        prompt=expert.prompt,
        model=expert.model,
        provider_id=expert.provider_id,
        thinking=expert.thinking,
        reasoning_level=expert.reasoning_level,
        runtime_revision=expert.runtime_revision or 1,
        a2ui_enabled=bool(workspace.a2ui_enabled),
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


def ensure_workspace_runtime_config(
    session: Session,
    profile,
    *,
    data_dir: Path | None = None,
) -> WorkspaceRuntimeConfigRecord | None:
    """过渡镜像：旧 Profile 写路径同时维护 default WRC，05 切换写路径后移除。"""
    if getattr(profile, "kind", None) != "default":
        return None
    existing = session.scalar(
        select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.legacy_profile_id == profile.id)
    )
    if existing is None:
        runtime_home = (
            str(workspace_runtime_home(data_dir, profile.workspace_id)) if data_dir is not None else profile.agent_home
        )
        if data_dir is not None:
            ensure_private_dir(Path(runtime_home))
        existing = WorkspaceRuntimeConfigRecord(
            id=new_id(),
            workspace_id=profile.workspace_id,
            legacy_profile_id=profile.id,
            runtime_id=profile.id,
            name=profile.name,
            model=profile.model,
            prompt=profile.prompt,
            provider_id=profile.provider_id,
            thinking=profile.thinking,
            reasoning_level=profile.reasoning_level,
            runtime_revision=profile.runtime_revision or 1,
            runtime_home=runtime_home,
            legacy_agent_home=profile.agent_home,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )
        session.add(existing)
        session.flush()
        return existing
    existing.workspace_id = profile.workspace_id
    existing.runtime_id = profile.id
    existing.name = profile.name
    existing.model = profile.model
    existing.prompt = profile.prompt
    existing.provider_id = profile.provider_id
    existing.thinking = profile.thinking
    existing.reasoning_level = profile.reasoning_level
    existing.runtime_revision = profile.runtime_revision or 1
    if not existing.runtime_home:
        existing.runtime_home = profile.agent_home
    existing.legacy_agent_home = profile.agent_home
    existing.updated_at = profile.updated_at
    return existing
