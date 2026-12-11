"""HTTP 传输入口：按资源组织 routers，并按既有顺序聚合以保持 OpenAPI 契约。"""

from __future__ import annotations

from fastapi import APIRouter

from api.constants import WORKSPACE_PICK_PATH, WORKSPACE_PICK_ROUTE
from api.routes import (
    artifacts,
    conversations,
    experts,
    memory_commits,
    providers,
    runs,
    system,
    workspace_experts,
    workspaces,
)

router = APIRouter()
# 顺序与拆分前的 api.py 注册顺序一致，避免路径/operationId 与匹配优先级变化。
router.include_router(runs.trace_router)
router.include_router(system.router)
router.include_router(experts.router)
router.include_router(workspace_experts.router)
router.include_router(memory_commits.router)
router.include_router(conversations.list_router)
router.include_router(workspaces.router)
router.include_router(conversations.lifecycle_router)
router.include_router(providers.router)
router.include_router(conversations.run_router)
router.include_router(runs.router)
router.include_router(conversations.action_router)
router.include_router(artifacts.router)

__all__ = ["WORKSPACE_PICK_PATH", "WORKSPACE_PICK_ROUTE", "router"]
