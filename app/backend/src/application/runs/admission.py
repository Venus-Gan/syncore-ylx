from __future__ import annotations

import asyncio
from collections import defaultdict
from pathlib import Path
from typing import Any, Protocol

from application.runs.expert import effective_expert
from application.runs.locking import locked_many
from application.runs.ports import RuntimeAdapter, ToolchainGrantResolver
from application.sqlite_write_worker import SQLiteWriteWorker, run_sqlite_write
from domain.conversation_inputs import CompletedAttempt, ConfirmInput, RunControlCommand
from domain.policy import workspace_sandbox_policy
from domain.run_attempts import AdmittedRun, CommittedApproval, ModelSelection
from domain.toolchain import ToolchainGrant, ToolchainUnavailable
from errors import ConflictError, WorkbenchError


def _immutable_admission(result: tuple[Any, bool]) -> tuple[AdmittedRun, bool]:
    record, replay = result
    return AdmittedRun.from_record(record), replay


class AdmissionStore(Protocol):
    """Run 准入所需的最小持久化能力；由外层 facade 注入具体实现。"""

    def get_conversation(self, conversation_id: str) -> Any: ...

    def get_run(self, run_id: str) -> Any: ...

    def has_active_execution_for_workspace_expert(self, workspace_expert_id: str) -> bool: ...

    def active_run_for_conversation(self, conversation_id: str) -> Any | None: ...

    def runtime_identity_for_conversation(self, conversation: Any) -> Any: ...

    def resolve_run_composition(self, conversation: Any) -> Any: ...

    def require_workspace_expert_execution(self, workspace_expert_id: str, *, workspace_id: str) -> Any: ...

    def get_workspace(self, workspace_id: str) -> Any: ...

    def get_expert(self, expert_id: str) -> Any: ...

    def expert_id_for_workspace_expert(self, workspace_expert_id: str) -> str | None: ...

    def find_run_by_operation(self, conversation_id: str, operation_id: str) -> Any | None: ...

    def create_run(
        self,
        conversation_id: str,
        operation_id: str,
        message: str,
        runtime_request: Any = None,
        *,
        toolchain: ToolchainGrant | None = None,
    ) -> tuple[Any, bool]: ...

    def input_receipt(self, conversation_id: str, input_id: str) -> dict: ...

    def queue_head_ready(self, conversation_id: str, attempt_id: str) -> bool: ...

    def promote_queued_input(
        self,
        conversation_id: str,
        trigger: CompletedAttempt | ConfirmInput,
        *,
        runtime_request,
        composition,
        identity,
        toolchain,
    ) -> tuple[AdmittedRun, str] | None: ...

    def resume_checkpoint(self, run_id: str) -> tuple: ...

    def resume_run(self, run_id, source, overrides, identity, request, toolchain) -> CommittedApproval: ...

    def current_attempt_id(self, run_id: str) -> str | None: ...

    def retry_control(self, command: RunControlCommand) -> tuple[Any, str | None, dict]: ...

    def retry_run(self, run_id: str, *, expected_attempt_id: str | None) -> tuple[Any, str]: ...


class RunAdmission:
    """Run 准入：在运行身份临界区内解析执行配置并持久化 Run。"""

    def __init__(
        self,
        store: AdmissionStore,
        runtime: RuntimeAdapter,
        toolchain_resolver: ToolchainGrantResolver | None = None,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        self.store = store
        self.runtime = runtime
        self.toolchain_resolver = toolchain_resolver
        self.write_worker = write_worker
        self.runtime_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.conversation_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def locked_runtimes(self, runtime_ids):
        """按 ID 排序获取多个运行身份临界区，避免配置变更与 Run 准入交错。"""
        return locked_many(self.runtime_locks, runtime_ids)

    def locked_conversations(self, conversation_ids):
        """组合草稿更新与准入共用会话临界区，避免等待窗口内身份切换。"""
        return locked_many(self.conversation_locks, conversation_ids)

    def _lock_ids_for_identity(self, identity: Any) -> set[str]:
        """运行身份锁集合：实例本身与所属 Expert 必须共用同一把锁。"""
        lock_ids = {identity.runtime_id}
        if identity.scope_kind == "workspace_expert":
            owner_id = self.store.expert_id_for_workspace_expert(identity.scope_id)
            if owner_id:
                lock_ids.add(owner_id)
        return lock_ids

    async def admit_run(self, conversation_id: str, operation_id: str, message: str) -> tuple:
        """先持有会话锁，再在运行身份锁内冻结配置并持久化 Run。"""
        async with self.locked_conversations({conversation_id}):
            return await self._admit_run_locked(conversation_id, operation_id, message)

    async def promote_queued_input(self, completed_run_id: str, attempt_id: str) -> tuple[AdmittedRun, str] | None:
        """只为当前待投递的队首准备执行环境，写事务内重新校验完成条件。"""
        completed = self.store.get_run(completed_run_id)
        async with self.locked_conversations({completed.conversation_id}):
            return await self.promote_locked(completed, attempt_id)

    async def promote_locked(self, completed, attempt_id: str) -> tuple[AdmittedRun, str] | None:
        """调用方已持有会话锁，普通 Run 不得在成功提交与队首领取之间插入。"""
        conversation_id = completed.conversation_id
        if not self.store.queue_head_ready(conversation_id, attempt_id):
            return None
        return await self._deliver_locked(conversation_id, CompletedAttempt(completed.id, attempt_id))

    async def confirm_input(self, conversation_id: str, input_id: str) -> tuple[AdmittedRun, str] | None:
        async with self.locked_conversations({conversation_id}):
            receipt = self.store.input_receipt(conversation_id, input_id)
            if receipt["status"] == "consumed":
                return None
            if receipt["status"] != "queued" or self.store.active_run_for_conversation(conversation_id):
                raise ConflictError("control_target_conflict", "仅空闲会话可确认待投递队首")
            promoted = await self._deliver_locked(conversation_id, ConfirmInput(input_id))
            if promoted is None:
                raise ConflictError("control_target_conflict", "会话或队首已变化，无法确认")
            return promoted

    async def _deliver_locked(
        self, conversation_id: str, trigger: CompletedAttempt | ConfirmInput
    ) -> tuple[AdmittedRun, str] | None:
        identity = self.store.runtime_identity_for_conversation(self.store.get_conversation(conversation_id))
        lock_ids = self._lock_ids_for_identity(identity)
        async with self.locked_runtimes(lock_ids):
            current = self.store.get_conversation(conversation_id)
            if current.archived_at is not None:
                return None
            resolved = self._resolve_locked(current, lock_ids)
            if resolved is None:
                return None
            composition, identity = resolved
            toolchain, runtime_request = await self._prepare_execution(identity, current)
            return await run_sqlite_write(
                self.write_worker,
                lambda: self.store.promote_queued_input(
                    conversation_id,
                    trigger,
                    runtime_request=runtime_request,
                    composition=composition,
                    identity=identity,
                    toolchain=toolchain,
                ),
            )

    async def resume_run(self, run_id: str, attempt_id: str | None) -> CommittedApproval:
        run = self.store.get_run(run_id)
        async with (
            self.locked_conversations({run.conversation_id}),
            self.locked_runtimes(self._lock_ids_for_identity(run)),
        ):
            source = self.store.resume_checkpoint(run_id)
            if attempt_id is not None and attempt_id != source[0]:
                raise ConflictError("resume_status_conflict", "目标 Attempt 已变化")
            try:
                current = self.store.get_conversation(run.conversation_id)
                _, identity = self.store.resolve_run_composition(current)
                overrides = ModelSelection.from_config(current)
                if (
                    current.archived_at
                    or identity.runtime_id != run.runtime_id
                    or identity.scope_kind != run.scope_kind
                    or identity.scope_id != run.scope_id
                    or identity.runtime_revision != run.runtime_revision
                    or (identity.workspace_id and self.store.get_workspace(identity.workspace_id).archived_at)
                    or (identity.scope_kind == "expert" and self.store.get_expert(identity.scope_id).archived_at)
                ):
                    raise ConflictError("resume_config_changed", "当前作用域或版本已变化")
                if identity.scope_kind == "workspace_expert":
                    self.store.require_workspace_expert_execution(identity.scope_id, workspace_id=identity.workspace_id)
                grant, request = await self._prepare_execution(identity, current)
            except (ValueError, OSError, RuntimeError) as exc:
                raise ConflictError("resume_config_changed", "无法确认当前配置") from exc
            try:
                position = await self.runtime.checkpoint(identity.runtime_id, run.conversation_id)
            except (OSError, RuntimeError, ValueError, LookupError) as exc:
                raise ConflictError("resume_checkpoint_missing", "运行时断点不可用") from exc
            if position is None:
                raise ConflictError("resume_checkpoint_missing", "运行时没有可用断点")
            if position != source[1]:
                raise ConflictError("resume_checkpoint_changed", "运行时断点或版本已变化")
            return await run_sqlite_write(
                self.write_worker, lambda: self.store.resume_run(run_id, source, overrides, identity, request, grant)
            )

    async def retry_run(
        self, run_id: str, attempt_id: str | None = None, *, command: RunControlCommand | None = None
    ) -> tuple:
        """重试沿用主准入的会话锁→运行身份锁顺序，不与子调用或配置变更交错。"""
        run = self.store.get_run(run_id)
        attempt_id = attempt_id or self.store.current_attempt_id(run_id)
        lock_ids = self._lock_ids_for_identity(run)
        async with self.locked_conversations({run.conversation_id}), self.locked_runtimes(lock_ids):

            def retry():
                if command is not None:
                    record, message, receipt = self.store.retry_control(command)
                    return AdmittedRun.from_record(record), message, receipt
                record, message = self.store.retry_run(run_id, expected_attempt_id=attempt_id)
                return AdmittedRun.from_record(record), message

            return await run_sqlite_write(self.write_worker, retry)

    def _resolve_toolchain(self, *, working_root: Path, readable_roots, writable_roots):
        """resolver 显式失败关闭；解析失败不得回退到无 grant 的系统模式。"""
        if self.toolchain_resolver is None:
            return None
        try:
            return self.toolchain_resolver.resolve(
                working_root=working_root,
                readable_roots=readable_roots,
                writable_roots=writable_roots,
            )
        except ToolchainUnavailable as exc:
            raise WorkbenchError("toolchain_unavailable", "工具链不可用，拒绝创建 RunAttempt", 503) from exc

    async def _prepare_execution(self, identity, current):
        """主准入与 Resume 共用同一策略、工具链和 Provider 冻结准备。"""
        policy = workspace_sandbox_policy(identity.workspace)
        grant = self._resolve_toolchain(
            working_root=Path(identity.workspace),
            readable_roots=policy.readable_roots,
            writable_roots=policy.writable_roots,
        )
        options = {"toolchain_manifest_hash": grant.manifest_hash} if grant else {}
        request = await self.runtime.prepare_request(effective_expert(identity, current), **options)
        return grant, request

    def _resolve_locked(self, current, lock_ids):
        conversation_id = current.id
        # 锁外到锁内的等待窗口里运行身份可能已更新；锁 ID 可以使用初始身份，
        # 但进入临界区后必须按当前所有权重新解析，不能复用旧快照。
        composition, identity = self.store.resolve_run_composition(current)
        if self._lock_ids_for_identity(identity) != lock_ids:
            return None
        if identity.scope_kind == "expert":
            expert_record = self.store.get_expert(identity.scope_id)
            if expert_record.archived_at is not None:
                raise ConflictError("expert_archived", "所属 Expert 已归档，请先恢复后再运行")
        elif identity.scope_kind == "workspace_expert":
            self.store.require_workspace_expert_execution(
                identity.scope_id,
                workspace_id=identity.workspace_id,
            )
            if self.store.active_run_for_conversation(
                conversation_id
            ) is None and self.store.has_active_execution_for_workspace_expert(identity.scope_id):
                raise ConflictError("workspace_expert_busy", "该 WorkspaceExpert 仍有活动执行")
        # 独立 Expert 的来源 Workspace 可能已永久删除；此时 working_root 仍是
        # 受管执行根，不能再按空 workspace_id 查询 Workspace 触发 404。
        if identity.workspace_id:
            workspace = self.store.get_workspace(identity.workspace_id)
            if workspace.archived_at is not None:
                raise ConflictError("workspace_archived", "所属工作区已归档，请先恢复")
        return composition, identity

    async def _admit_run_locked(self, conversation_id: str, operation_id: str, message: str) -> tuple:
        while True:
            conversation = self.store.get_conversation(conversation_id)
            initial_identity = self.store.runtime_identity_for_conversation(conversation)
            lock_ids = self._lock_ids_for_identity(initial_identity)
            async with self.locked_runtimes(lock_ids):
                result = await self._admit_run_in_locked(conversation_id, operation_id, message, lock_ids)
                if result is not None:
                    return result

    async def _admit_run_in_locked(
        self, conversation_id: str, operation_id: str, message: str, lock_ids: set[str]
    ) -> tuple | None:
        """在已持有的锁内复核身份；锁集合变化返回 None 让外层全放后重取。"""
        current = self.store.get_conversation(conversation_id)
        if current.archived_at is not None:
            raise ConflictError("conversation_archived", "会话已归档，请先恢复后再运行")
        # 幂等重放先于当前组合解析；已归档执行者不能污染已存在 Run 的结果。
        if self.store.find_run_by_operation(conversation_id, operation_id) is not None:
            return await run_sqlite_write(
                self.write_worker,
                lambda: _immutable_admission(self.store.create_run(conversation_id, operation_id, message)),
            )
        resolved = self._resolve_locked(current, lock_ids)
        if resolved is None:
            return None
        composition, identity = resolved
        if self.store.find_run_by_operation(conversation_id, operation_id) is not None:
            return await run_sqlite_write(
                self.write_worker,
                lambda: _immutable_admission(self.store.create_run(conversation_id, operation_id, message)),
            )
        toolchain, runtime_request = await self._prepare_execution(identity, current)
        return await run_sqlite_write(
            self.write_worker,
            lambda: _immutable_admission(
                self.store.create_run(
                    conversation_id,
                    operation_id,
                    message,
                    runtime_request=runtime_request,
                    composition=composition,
                    identity=identity,
                    toolchain=toolchain,
                )
            ),
        )
