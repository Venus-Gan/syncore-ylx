"""运行身份解析：Workspace 由 WorkspaceRuntimeConfig 解释，用户 Expert 由 experts 解释。

Run 恢复和 Artifact 下载只依赖本模块，并必须显式传入 scope_kind/scope_id；
旧 agent_profiles 只存在于 0001–0017 历史迁移，不再参与当前身份解析。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from db_models import (
    ExpertRecord,
    WorkspaceExpertRecord,
    WorkspaceRecord,
    WorkspaceRuntimeConfigRecord,
    iso_now,
    new_id,
)
from errors import WorkbenchError
from runtime_homes import ensure_private_dir, workspace_runtime_home
from runtime_request import runtime_memory_namespace


@dataclass(frozen=True)
class RuntimeIdentity:
    runtime_id: str
    scope_kind: str
    scope_id: str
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
    memory_namespace: str

    @property
    def id(self) -> str:
        return self.runtime_id

    @property
    def kind(self) -> str:
        """兼容现有视图字段；值就是显式 scope_kind。"""
        return self.scope_kind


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
        scope_kind="workspace",
        scope_id=workspace.id,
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
        memory_namespace=runtime_memory_namespace(config.runtime_id),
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
        scope_kind="expert",
        scope_id=expert.id,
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
        memory_namespace=runtime_memory_namespace(expert.id),
    )


def workspace_expert_config(instance: WorkspaceExpertRecord) -> dict:
    """主执行与子调用共享固定基线。缺失时只保留身份，不能拿覆盖或实时定义冒充旧版。

    历史读取、幂等重放和取消仍需解析身份；新执行在作用域、归档检查后拒绝空配置。
    """
    base = instance.pinned_config
    overrides = instance.config_overrides if base else {}
    base = base or {"prompt": "", "model": "", "provider_id": None, "thinking": None, "reasoning_level": None}
    return {
        "prompt": overrides.get("prompt", base["prompt"]),
        "model": overrides.get("model", base["model"]),
        "provider_id": overrides.get("provider_id", base["provider_id"]),
        "thinking": overrides.get("thinking", base["thinking"]),
        "reasoning_level": overrides.get("reasoning_level", base["reasoning_level"]),
        "runtime_revision": instance.expert_revision,
    }


def _workspace_expert_identity(session: Session, instance: WorkspaceExpertRecord) -> RuntimeIdentity:
    expert = session.get(ExpertRecord, instance.expert_id)
    workspace = _workspace(session, instance.workspace_id)
    config = session.scalar(
        select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.workspace_id == workspace.id)
    )
    if expert is None or config is None:
        raise WorkbenchError("runtime_not_found", "WorkspaceExpert 缺少可解析的运行身份", 404)
    return RuntimeIdentity(
        runtime_id=instance.id,
        scope_kind="workspace_expert",
        scope_id=instance.id,
        workspace_id=workspace.id,
        workspace=workspace.root_path,
        agent_home=instance.runtime_home,
        name=expert.name,
        **workspace_expert_config(instance),
        a2ui_enabled=bool(workspace.a2ui_enabled),
        # 参与者只共享 Workspace runtime 的长期记忆命名空间，不派生实例私有 namespace。
        memory_namespace=runtime_memory_namespace(config.runtime_id),
    )


def resolve_runtime_identity(
    session: Session,
    runtime_id: str,
    *,
    scope_kind: str,
    scope_id: str | None = None,
    workspace_id: str | None = None,
) -> RuntimeIdentity:
    """按显式 scope 解析运行身份；同一 runtime_id 不会在另一 ID 空间中回退查找。"""
    if not runtime_id:
        raise WorkbenchError("runtime_not_found", "Run 缺少运行身份", 404)
    if scope_kind == "workspace":
        config = session.scalar(
            select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.runtime_id == runtime_id)
        )
        if config is None or (scope_id is not None and config.workspace_id != scope_id):
            raise WorkbenchError("runtime_not_found", "Run 的 Workspace 运行身份不存在", 404)
        return _workspace_identity(session, config)
    if scope_kind == "workspace_expert":
        if scope_id is not None and scope_id != runtime_id:
            raise WorkbenchError("runtime_not_found", "Run 的 WorkspaceExpert 作用域与运行身份不一致", 404)
        instance = session.get(WorkspaceExpertRecord, runtime_id)
        if instance is None:
            raise WorkbenchError("runtime_not_found", "Run 的 WorkspaceExpert 运行身份不存在", 404)
        if workspace_id is not None and instance.workspace_id != workspace_id:
            raise WorkbenchError("runtime_not_found", "WorkspaceExpert 不属于 Run 的 Workspace", 404)
        return _workspace_expert_identity(session, instance)
    if scope_kind == "expert":
        if scope_id is not None and scope_id != runtime_id:
            raise WorkbenchError("runtime_not_found", "Run 的 Expert 作用域与运行身份不一致", 404)
        expert = session.get(ExpertRecord, runtime_id)
        if expert is None:
            raise WorkbenchError("runtime_not_found", "Run 的 Expert 运行身份不存在", 404)
        return _expert_identity(session, expert, workspace_id=workspace_id)
    raise WorkbenchError("runtime_scope_invalid", "Run 缺少有效的 scope_kind", 500)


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
