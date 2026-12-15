from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from errors import WorkbenchError


@dataclass(frozen=True)
class RuntimeRequest:
    """一次 Run 使用的不可变运行时与模型选择快照。"""

    runtime_id: str
    workspace_id: str
    workspace_dir: str
    agent_home: str
    system_prompt: str
    provider_id: str | None
    model: str
    thinking: bool | None
    runtime_revision: int
    config_hash: str
    a2ui_enabled: bool = True
    reasoning_level: str | None = None
    # 只供观测关联，不写入 Run 快照；由 coordinator 从持久化 Run 重建。
    run_context: dict[str, str] | None = None
    # H2 持久 RunAttempt 前的显式关联入口；不得用 run_id 冒充公开 attempt_id。
    attempt_id: str | None = None
    # Workspace 共享长期记忆命名空间；为空时按 runtime_id 派生兼容命名空间。
    memory_namespace: str | None = None
    # 只有 Workspace 主 Agent 的 Run 可以挂载受控 ask_expert。
    allow_ask_expert: bool = False
    # 由 Host 授权，恢复时只信任已复核的冻结 grant。
    allow_shell: bool = False

    @property
    def resolved_memory_namespace(self) -> str:
        return self.memory_namespace or runtime_memory_namespace(self.runtime_id)

    @property
    def event_attempt_id(self) -> str | None:
        """只返回调用方显式给出的 Attempt 关联，不从 Run/Expert 推导。"""
        if self.attempt_id:
            return self.attempt_id
        if self.run_context:
            return self.run_context.get("attempt_id") or None
        return None

    @property
    def model_ref(self) -> str | None:
        if not self.provider_id:
            return None
        return f"{self.provider_id}/{self.model}"

    def run_snapshot(self) -> dict[str, str | int | bool | None]:
        """返回可直接写入 RunRecord 的字段，调用方不得据此重新推导运行时选择。"""
        return {
            "workspace_id": self.workspace_id,
            "runtime_id": self.runtime_id,
            "provider_id": self.provider_id,
            "model": self.model,
            "thinking": self.thinking,
            "runtime_revision": self.runtime_revision,
            "config_hash": self.config_hash,
            "a2ui_enabled": self.a2ui_enabled,
            "reasoning_level": self.reasoning_level,
        }

    @classmethod
    def from_run(cls, run, expert, system_prompt: str) -> RuntimeRequest:
        """用 Run 中持久化的选择重建执行快照；prompt 必须来自 Snapshot。"""
        if not system_prompt:
            raise WorkbenchError(
                "execution_snapshot_prompt_missing",
                "ExecutionSnapshot 缺少冻结 prompt，拒绝回退 live Expert",
                500,
            )
        return cls(
            runtime_id=run.runtime_id or expert.id,
            workspace_id=run.workspace_id or expert.workspace_id,
            workspace_dir=str(Path(expert.workspace).resolve()),
            agent_home=str(Path(expert.agent_home).resolve()),
            system_prompt=system_prompt,
            provider_id=run.provider_id,
            model=run.model or expert.model,
            thinking=run.thinking,
            runtime_revision=run.runtime_revision or 1,
            config_hash=run.config_hash or "",
            a2ui_enabled=bool(run.a2ui_enabled),
            reasoning_level=getattr(run, "reasoning_level", None),
            allow_shell=getattr(run, "shell_granted", False) is True,
            allow_ask_expert=getattr(expert, "kind", None) == "workspace",
            run_context={
                "operation_id": str(run.operation_id),
                "run_id": str(run.id),
                "conversation_id": str(run.conversation_id),
            },
        )


def config_hash(payload: dict) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def runtime_memory_namespace(runtime_id: str) -> str:
    """把任意 Host runtime id 映射为安全的 SQLite/内存命名空间。"""
    digest = hashlib.sha256(runtime_id.encode("utf-8")).hexdigest()[:24]
    return f"syncore_{digest}"
