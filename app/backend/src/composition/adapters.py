"""具体 adapter：实现 application 拥有的窄 ports；路由不得绕过本层。"""

from __future__ import annotations

import logging
import os
import stat
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from sqlalchemy import select

from application.artifacts.ports import ArtifactBytes, ArtifactFile, ArtifactRead
from application.runs.expert import effective_expert
from application.runs.ports import RuntimeExpertView
from application.sqlite_write_worker import SQLiteWriteSettledCancelled, run_sqlite_write
from application.views import (
    ConversationParticipantView,
    ConversationView,
    ExpertView,
    HomeFailure,
    HostHome,
    MemoryCommitView,
    ProviderDiscoveryResult,
    ProviderDraft,
    ProviderExportView,
    ProviderModelInput,
    ProviderPresetView,
    ProviderView,
    RunAdmissionResult,
    RuntimeHomeSummary,
    RunTraceView,
    RunView,
    SecretStoreStatusView,
    WorkspaceExpertView,
    WorkspaceView,
)
from artifacts import is_spool_filename, open_artifact, spool_attempt_directory
from composition.records import (
    conversation_participant_view,
    conversation_view,
    expert_view,
    memory_commit_view,
    provider_model_view,
    provider_preset_view,
    provider_view,
    run_trace_view,
    run_view,
    runtime_config_view,
    snapshot_view,
    workspace_expert_view,
    workspace_view,
)
from db_models import ArtifactRecord, RunRecord, WorkspaceRetentionRecord, iso_now
from domain.conversation_inputs import ConversationInputCommand, RunControlCommand
from domain.shell import ShellApprovalError
from domain.side_effect import SideEffectSettlement
from errors import WorkbenchError
from execution.change_set_store import ChangeSetPatchRangeError, ChangeSetPatchStore
from execution.spool import ExecutionSpool
from persistence.repositories.spool import (
    authorized_change_set_patch_root,
    authorized_spool_root,
    authorized_spool_roots_for_conversation,
    authorized_spool_roots_for_workspace,
)
from providers import ProviderModel, ProviderRecord, ProviderService
from run_trace import build_run_trace
from system_open import choose_directory, reveal_directory

logger = logging.getLogger("syncore.workbench.artifacts")


def _attempt_has_managed_entries(root: Path, attempt_id: str) -> bool:
    """非 Linux 无法安全删除 Linux spool；仅对实际存在的目标 Attempt 失败关闭。"""
    attempt = root / spool_attempt_directory(attempt_id)
    try:
        info = attempt.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if not stat.S_ISDIR(info.st_mode):
        return True
    try:
        with os.scandir(attempt) as entries:
            return any(is_spool_filename(entry.name) for entry in entries)
    except FileNotFoundError:
        return False
    except OSError:
        return True


class SpoolCleanupAdapter:
    """按已核实 Run/Attempt 归属清理受管 spool 与 ChangeSet patch；失败不删除 DB 或 Home。"""

    def __init__(self, store: Any):
        self.store = store

    def delete_conversation(self, conversation_id: str) -> None:
        try:
            with self.store.sessions() as session:
                targets = authorized_spool_roots_for_conversation(session, self.store.data_dir, conversation_id)
                change_set_files = _change_set_patch_files(session, self.store.data_dir, conversation_id)
        except (OSError, ValueError) as exc:
            logger.warning(
                "execution spool cleanup authorization failed",
                extra={
                    "event": "artifact.spool_delete_failed",
                    "context": {"conversation_id": conversation_id},
                },
            )
            raise WorkbenchError("artifact_spool_delete_failed", "受管输出清理失败，删除已中止", 409) from exc
        self._delete(targets, conversation_id=conversation_id)
        _delete_files(change_set_files, conversation_id=conversation_id)

    def delete_workspace(self, workspace_id: str) -> None:
        try:
            with self.store.sessions() as session:
                targets = authorized_spool_roots_for_workspace(session, self.store.data_dir, workspace_id)
                change_set_files = _change_set_patch_files_for_workspace(session, self.store.data_dir, workspace_id)
        except (OSError, ValueError) as exc:
            logger.warning(
                "execution spool cleanup authorization failed",
                extra={
                    "event": "artifact.spool_delete_failed",
                    "context": {"workspace_id": workspace_id},
                },
            )
            raise WorkbenchError("artifact_spool_delete_failed", "受管输出清理失败，删除已中止", 409) from exc
        self._delete(targets, workspace_id=workspace_id)
        _delete_files(change_set_files, workspace_id=workspace_id)

    @staticmethod
    def _delete(
        targets: list[tuple[Path, str]],
        *,
        conversation_id: str | None = None,
        workspace_id: str | None = None,
    ) -> None:
        for root, attempt_id in targets:
            if sys.platform != "linux":
                if _attempt_has_managed_entries(root, attempt_id):
                    logger.warning(
                        "execution spool requires Linux cleanup",
                        extra={
                            "event": "artifact.spool_delete_failed",
                            "context": {
                                "conversation_id": conversation_id,
                                "workspace_id": workspace_id,
                                "attempt_id": attempt_id,
                            },
                        },
                    )
                    raise WorkbenchError("artifact_spool_delete_failed", "受管输出清理失败，删除已中止", 409)
                continue
            try:
                ExecutionSpool(root, attempt_id).delete_attempt()
            except (OSError, ValueError) as exc:
                logger.warning(
                    "execution spool cleanup failed",
                    extra={
                        "event": "artifact.spool_delete_failed",
                        "context": {
                            "conversation_id": conversation_id,
                            "workspace_id": workspace_id,
                            "attempt_id": attempt_id,
                        },
                    },
                )
                raise WorkbenchError("artifact_spool_delete_failed", "受管输出清理失败，删除已中止", 409) from exc


def _change_set_patch_files(session, data_dir: Path, conversation_id: str) -> list[tuple[Path, str, int, str]]:
    run_ids = select(RunRecord.id).where(RunRecord.conversation_id == conversation_id)
    artifacts = session.scalars(
        select(ArtifactRecord).where(
            ArtifactRecord.run_id.in_(run_ids),
            ArtifactRecord.root_kind == "change_set_patch",
        )
    )
    paths: list[tuple[Path, str, int, str]] = []
    for item in artifacts:
        root = authorized_change_set_patch_root(session, data_dir, item, conversation_id)
        paths.append((root, item.id, item.size, item.content_hash))
    return paths


def _change_set_patch_files_for_workspace(
    session, data_dir: Path, workspace_id: str
) -> list[tuple[Path, str, int, str]]:
    conversation_ids = list(
        session.scalars(select(RunRecord.conversation_id).where(RunRecord.workspace_id == workspace_id))
    )
    paths: list[tuple[Path, str, int, str]] = []
    for conversation_id in dict.fromkeys(conversation_ids):
        paths.extend(_change_set_patch_files(session, data_dir, conversation_id))
    return paths


def _delete_files(
    paths: list[tuple[Path, str, int, str]],
    *,
    conversation_id: str | None = None,
    workspace_id: str | None = None,
) -> None:
    for root, artifact_id, size, sha256 in paths:
        try:
            ChangeSetPatchStore(root).delete(artifact_id, size=size, sha256=sha256)
        except (OSError, ValueError) as exc:
            logger.warning(
                "ChangeSet patch cleanup failed",
                extra={
                    "event": "artifact.change_set_delete_failed",
                    "context": {"conversation_id": conversation_id, "workspace_id": workspace_id},
                },
            )
            raise WorkbenchError("artifact_spool_delete_failed", "受管 ChangeSet 清理失败，删除已中止", 409) from exc


class WorkspaceStoreAdapter:
    """Workspace 读取、写入与删除后保留记录的窄适配。"""

    def __init__(self, service: Any, store: Any):
        self.service = service
        self.store = store

    def list(self, archived: bool = False) -> list[WorkspaceView]:
        return [workspace_view(item) for item in self.service.list(archived)]

    def current_id(self) -> str:
        return self.service.current_id()

    def get(self, workspace_id: str) -> WorkspaceView:
        return workspace_view(self.service.get(workspace_id))

    def runtime_config(self, workspace_id: str):
        return runtime_config_view(self.store.get_workspace_runtime_config(workspace_id))

    def create(self, root_path: str, name: str | None) -> WorkspaceView:
        return workspace_view(self.service.create(root_path, name))

    def update(self, workspace_id: str, name: str | None, a2ui_enabled: bool | None) -> WorkspaceView:
        return workspace_view(self.service.update(workspace_id, name, a2ui_enabled))

    def update_runtime_config(
        self,
        workspace_id: str,
        *,
        prompt: str | None,
        provider_id: str | None,
        provider_id_set: bool,
        model: str | None,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
        expected_revision: int | None,
    ):
        return runtime_config_view(
            self.store.update_workspace_runtime_config(
                workspace_id,
                prompt=prompt,
                provider_id=provider_id,
                provider_id_set=provider_id_set,
                model=model,
                thinking=thinking,
                thinking_set=thinking_set,
                reasoning_level=reasoning_level,
                reasoning_level_set=reasoning_level_set,
                expected_revision=expected_revision,
            )
        )

    def activate(self, workspace_id: str) -> WorkspaceView:
        return workspace_view(self.service.activate(workspace_id))

    def archive(self, workspace_id: str) -> WorkspaceView:
        return workspace_view(self.service.archive(workspace_id))

    def unarchive(self, workspace_id: str) -> WorkspaceView:
        return workspace_view(self.service.unarchive(workspace_id))

    def runtime_homes_for_workspace(self, workspace_id: str) -> list[RuntimeHomeSummary]:
        return [
            RuntimeHomeSummary(runtime_id=item.runtime_id, runtime_home=item.runtime_home)
            for item in self.service.runtime_homes_for_workspace(workspace_id)
        ]

    def conversation_ids_for_workspace(self, workspace_id: str) -> list[str]:
        return self.service.conversation_ids_for_workspace(workspace_id)

    def active_run_for_conversation(self, conversation_id: str) -> object | None:
        return self.store.active_run_for_conversation(conversation_id)

    def delete_host(self, workspace_id: str, *, retain_agent_homes: bool, reason: str) -> list[HostHome]:
        homes = self.service.delete_host(
            workspace_id,
            retain_agent_homes=retain_agent_homes,
            reason=reason,
        )
        return [HostHome(runtime_id=runtime_id, path=path) for runtime_id, path in homes]

    def delete_agent_homes(self, homes: list[HostHome]) -> list[HomeFailure]:
        failed = self.service.delete_agent_homes([(item.runtime_id, item.path) for item in homes])
        return [HomeFailure(runtime_id=pid, path=path, detail=detail) for pid, path, detail in failed]

    def record_retention(
        self,
        workspace: WorkspaceView,
        runtime_id: str,
        agent_home: Path,
        reason: str,
        detail: str,
    ) -> None:
        with self.store.sessions.begin() as session:
            session.add(
                WorkspaceRetentionRecord(
                    workspace_id=workspace.id,
                    workspace_name=workspace.name,
                    workspace_root=workspace.root_path,
                    runtime_id=runtime_id,
                    agent_home=str(agent_home),
                    reason=reason,
                    detail=detail,
                    created_at=iso_now(),
                )
            )


class WorkspaceExpertStoreAdapter:
    """WorkspaceExpert 生命周期用例到持久化服务的窄适配。"""

    def __init__(self, lifecycle: Any):
        self.lifecycle = lifecycle

    def list(self, workspace_id: str, archived: bool = False) -> list[WorkspaceExpertView]:
        return [workspace_expert_view(item) for item in self.lifecycle.list(workspace_id, archived)]

    def get(self, workspace_expert_id: str) -> WorkspaceExpertView:
        return workspace_expert_view(self.lifecycle.get(workspace_expert_id))

    def create(
        self,
        *,
        workspace_id: str,
        expert_id: str,
        config_overrides: dict,
    ) -> WorkspaceExpertView:
        return workspace_expert_view(
            self.lifecycle.create(
                workspace_id=workspace_id,
                expert_id=expert_id,
                config_overrides=config_overrides,
            )
        )

    def update_config(
        self,
        workspace_expert_id: str,
        config_overrides: dict,
    ) -> tuple[WorkspaceExpertView, bool]:
        instance, changed = self.lifecycle.update_config(workspace_expert_id, config_overrides)
        return workspace_expert_view(instance), changed

    def sync(self, workspace_expert_id: str) -> tuple[WorkspaceExpertView, bool]:
        instance, changed = self.lifecycle.sync(workspace_expert_id)
        return workspace_expert_view(instance), changed

    def archive(self, workspace_expert_id: str) -> tuple[WorkspaceExpertView, bool]:
        instance, changed = self.lifecycle.archive(workspace_expert_id)
        return workspace_expert_view(instance), changed

    def delete(self, workspace_expert_id: str) -> None:
        self.lifecycle.delete(workspace_expert_id)


class WorkspaceExpertRuntimeAdapter:
    def __init__(self, coordinator: Any):
        self.coordinator = coordinator

    async def close_runtime(self, workspace_expert_id: str) -> None:
        await self.coordinator.runtime.close_runtime(workspace_expert_id)


class MemoryCommitStoreAdapter:
    """MemoryCommit 用例到持久化服务的窄适配。"""

    def __init__(self, service: Any):
        self.service = service

    def list(
        self,
        owner_kind: str,
        owner_id: str,
        *,
        review_status: str | None = None,
        include_revoked: bool = False,
        include_deleted: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[MemoryCommitView]:
        return [
            memory_commit_view(item)
            for item in self.service.list(
                owner_kind,
                owner_id,
                review_status=review_status,
                include_revoked=include_revoked,
                include_deleted=include_deleted,
                limit=limit,
                offset=offset,
            )
        ]

    def get(
        self,
        commit_id: str,
        owner_kind: str,
        owner_id: str,
        *,
        include_revoked: bool = False,
        include_deleted: bool = False,
    ) -> MemoryCommitView:
        return memory_commit_view(
            self.service.get(
                commit_id,
                owner_kind,
                owner_id,
                include_revoked=include_revoked,
                include_deleted=include_deleted,
            )
        )

    def create(
        self,
        *,
        owner_kind: str,
        owner_id: str,
        source_conversation_id: str | None,
        source_run_id: str | None,
        source_attempt_id: str | None,
        actor_kind: str,
        actor_id: str,
        content: str,
        content_hash: str,
        supersedes_id: str | None,
        idempotency_key: str | None,
    ) -> MemoryCommitView:
        return memory_commit_view(
            self.service.create(
                owner_kind=owner_kind,
                owner_id=owner_id,
                source_conversation_id=source_conversation_id,
                source_run_id=source_run_id,
                source_attempt_id=source_attempt_id,
                actor_kind=actor_kind,
                actor_id=actor_id,
                content=content,
                content_hash=content_hash,
                supersedes_id=supersedes_id,
                idempotency_key=idempotency_key,
            )
        )

    def copy(
        self,
        *,
        commit_id: str,
        source_owner_kind: str,
        source_owner_id: str,
        target_owner_kind: str,
        target_owner_id: str,
        actor_kind: str,
        actor_id: str,
        idempotency_key: str | None,
    ) -> MemoryCommitView:
        return memory_commit_view(
            self.service.copy(
                commit_id=commit_id,
                source_owner_kind=source_owner_kind,
                source_owner_id=source_owner_id,
                target_owner_kind=target_owner_kind,
                target_owner_id=target_owner_id,
                actor_kind=actor_kind,
                actor_id=actor_id,
                idempotency_key=idempotency_key,
            )
        )

    def review(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        decision: str,
        actor_kind: str,
        actor_id: str,
    ) -> MemoryCommitView:
        return memory_commit_view(
            self.service.review(
                commit_id,
                owner_kind=owner_kind,
                owner_id=owner_id,
                decision=decision,
                actor_kind=actor_kind,
                actor_id=actor_id,
            )
        )

    def revoke(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str,
        actor_id: str,
    ) -> MemoryCommitView:
        return memory_commit_view(
            self.service.revoke(
                commit_id,
                owner_kind=owner_kind,
                owner_id=owner_id,
                actor_kind=actor_kind,
                actor_id=actor_id,
            )
        )

    def delete(
        self,
        commit_id: str,
        *,
        owner_kind: str,
        owner_id: str,
        actor_kind: str,
        actor_id: str,
    ) -> None:
        self.service.delete(
            commit_id,
            owner_kind=owner_kind,
            owner_id=owner_id,
            actor_kind=actor_kind,
            actor_id=actor_id,
        )


class WorkspaceDirectoryAdapter:
    def choose(self) -> Path | None:
        return choose_directory()

    def reveal(self, path: Path) -> None:
        reveal_directory(path)


class ConversationStoreAdapter:
    """Conversation 读写与快照的窄适配；record 不越过本层。"""

    def __init__(self, store: Any, conversations: Any, coordinator: Any):
        self.store = store
        self.conversations = conversations
        self.coordinator = coordinator

    def list(
        self,
        workspace_id: str | None = None,
        expert_owner_id: str | None = None,
        *,
        archived: bool = False,
    ) -> list[ConversationView]:
        return [
            conversation_view(item)
            for item in self.store.list_conversations(
                workspace_id,
                expert_owner_id,
                archived=archived,
            )
        ]

    def get(self, conversation_id: str) -> ConversationView:
        return conversation_view(self.store.get_conversation(conversation_id))

    def snapshot(self, conversation_id: str) -> Any:
        return snapshot_view(self.coordinator.apply_snapshot(self.store.snapshot(conversation_id)))

    def create(
        self,
        workspace_id: str | None,
        title: str,
        *,
        expert_owner_id: str | None = None,
    ) -> ConversationView:
        return conversation_view(self.store.create_conversation(workspace_id, title, expert_owner_id=expert_owner_id))

    def rename(self, conversation_id: str, title: str) -> ConversationView:
        return self._project(self.conversations.rename(conversation_id, title))

    def archive(self, conversation_id: str) -> ConversationView:
        return self._project(self.conversations.archive(conversation_id))

    def unarchive(self, conversation_id: str) -> ConversationView:
        return self._project(self.conversations.unarchive(conversation_id))

    def update_model(
        self,
        conversation_id: str,
        provider_id: str,
        model: str,
        thinking: bool | None,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ConversationView:
        return self._project(
            self.conversations.update_model(
                conversation_id,
                provider_id,
                model,
                thinking,
                reasoning_level,
                reasoning_level_set,
            )
        )

    def participants(self, conversation_id: str) -> list[ConversationParticipantView]:
        return [conversation_participant_view(item) for item in self.conversations.participants(conversation_id)]

    def attach_participant(
        self,
        conversation_id: str,
        workspace_expert_id: str,
    ) -> ConversationParticipantView:
        return conversation_participant_view(
            self.conversations.attach_participant(conversation_id, workspace_expert_id)
        )

    def detach_participant(self, conversation_id: str, workspace_expert_id: str) -> None:
        self.conversations.detach_participant(conversation_id, workspace_expert_id)

    def update_next_composition(
        self,
        conversation_id: str,
        next_composition: dict | None,
    ) -> ConversationView:
        return self._project(self.conversations.update_next_composition(conversation_id, next_composition))

    def ensure_deletable(self, conversation_id: str) -> None:
        self.conversations.ensure_deletable(conversation_id)

    def delete(self, conversation_id: str) -> None:
        self.conversations.delete(conversation_id)

    def _project(self, record: Any) -> ConversationView:
        return conversation_view(self.store.project_conversation(record))


class ConversationExpertsAdapter:
    def __init__(self, store: Any):
        self.store = store

    def effective_expert(self, conversation_id: str) -> RuntimeExpertView:
        conversation = self.store.get_conversation(conversation_id)
        return effective_expert(self.store.runtime_identity_for_conversation(conversation), conversation)


class ConversationRuntimeAdapter:
    def __init__(self, coordinator: Any):
        self.coordinator = coordinator

    async def context_usage(self, expert: RuntimeExpertView, conversation_id: str) -> dict | None:
        return await self.coordinator.runtime.context_usage(expert, conversation_id)

    async def delete_conversation(self, expert: RuntimeExpertView, conversation_id: str) -> None:
        await self.coordinator.runtime.delete_conversation(expert, conversation_id)


class ProviderBindingAdapter:
    def __init__(self, providers: Any):
        self.providers = providers

    def validate_binding(self, provider_id: str | None, model_id: str | None) -> None:
        self.providers.validate_binding(provider_id, model_id)

    def validate_reasoning_level(self, provider_id: str, model_id: str, level: str | None) -> None:
        self.providers.validate_reasoning_level(provider_id, model_id, level)


class ExpertStoreAdapter:
    def __init__(self, store: Any, lifecycle: Any):
        self.store = store
        self.lifecycle = lifecycle

    def list(self) -> list[ExpertView]:
        return [expert_view(item) for item in self.store.list_experts()]

    def get(self, expert_id: str) -> ExpertView:
        return expert_view(self.store.get_expert(expert_id))

    def create(
        self,
        *,
        name: str,
        description: str | None,
        prompt: str,
        provider_id: str | None,
        model: str,
        thinking: bool | None,
        reasoning_level: str | None,
        source_workspace_id: str | None,
    ) -> ExpertView:
        return expert_view(
            self.lifecycle.create(
                name=name,
                description=description,
                prompt=prompt,
                provider_id=provider_id,
                model=model,
                thinking=thinking,
                reasoning_level=reasoning_level,
                source_workspace_id=source_workspace_id,
            )
        )

    def update(
        self,
        expert_id: str,
        name: str | None,
        description: str | None,
        description_set: bool,
        prompt: str | None,
        provider_id: str | None,
        model: str | None,
        provider_id_set: bool,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ExpertView:
        return expert_view(
            self.store.update_expert(
                expert_id,
                name,
                description,
                description_set,
                prompt,
                provider_id,
                model,
                provider_id_set,
                thinking,
                thinking_set,
                reasoning_level,
                reasoning_level_set,
            )
        )

    def archive(self, expert_id: str) -> ExpertView:
        return expert_view(self.lifecycle.archive(expert_id))

    def unarchive(self, expert_id: str) -> ExpertView:
        return expert_view(self.lifecycle.unarchive(expert_id))

    def delete(self, expert_id: str, *, confirm: bool) -> None:
        self.lifecycle.delete(expert_id, confirm=confirm)


class ExpertRuntimeAdapter:
    def __init__(self, coordinator: Any, store: Any):
        self.coordinator = coordinator
        self.store = store

    async def reconfigure(self, expert_id: str) -> None:
        identity = self.store.get_runtime_identity(expert_id, scope_kind="expert", scope_id=expert_id)
        await self.coordinator.runtime.reconfigure(identity)

    async def close_runtime(self, expert_id: str) -> None:
        await self.coordinator.runtime.close_runtime(expert_id)


class ProviderCatalogAdapter:
    def __init__(self, providers: ProviderService, secret_store: Any):
        self.providers = providers
        self.secret_store = secret_store

    def presets(self) -> list[ProviderPresetView]:
        return [provider_preset_view(item) for item in self.providers.presets()]

    def list(self) -> list[ProviderView]:
        return [provider_view(item, self.providers) for item in self.providers.list()]

    def get(self, provider_id: str) -> ProviderView:
        return provider_view(self.providers.get(provider_id), self.providers)

    def export_config(self) -> ProviderExportView:
        return ProviderExportView(payload=self.providers.export_config())

    def import_config(self, payload: dict) -> list[ProviderView]:
        return [provider_view(item, self.providers) for item in self.providers.import_config(payload)]

    def secret_status(self) -> SecretStoreStatusView:
        owner = self.secret_store() if callable(self.secret_store) else self.secret_store
        status = owner.status
        return SecretStoreStatusView(
            backend=status.backend,
            secure=status.secure,
            platform=status.platform,
            fallback=status.fallback,
            warning=status.warning,
        )


class ProviderWriterAdapter:
    def __init__(self, providers: ProviderService):
        self.providers = providers

    def create(self, draft: ProviderDraft) -> ProviderView:
        record = ProviderRecord(
            id=str(draft.id),
            name=draft.name,
            protocol=draft.protocol,
            base_url=draft.base_url,
            models_path=draft.models_path,
            default_headers=draft.default_headers,
            enabled=draft.enabled,
            models=[ProviderModel.from_dict(asdict(item)) for item in draft.models],
        )
        self.providers.create(record, draft.credential)
        return provider_view(record, self.providers)

    def update(
        self,
        provider_id: str,
        patch: dict,
        models: list[ProviderModelInput] | None = None,
    ) -> ProviderView:
        effective = dict(patch)
        if models is not None:
            effective["models"] = [asdict(item) for item in models]
        record = self.providers.update(provider_id, effective)
        return provider_view(record, self.providers)

    def delete(self, provider_id: str) -> set[str]:
        return self.providers.delete(provider_id)

    def set_credential(self, provider_id: str, secret: str) -> None:
        self.providers.set_credential(provider_id, secret)

    def delete_credential(self, provider_id: str) -> None:
        self.providers.delete_credential(provider_id)

    async def discover(
        self,
        *,
        provider_id: str | None,
        protocol: str,
        base_url: str,
        models_path: str | None,
        default_headers: dict[str, str],
        api_key: str | None,
    ) -> ProviderDiscoveryResult:
        models, warning = await self.providers.discover(
            provider_id=provider_id,
            protocol=protocol,
            base_url=base_url,
            models_path=models_path,
            default_headers=default_headers,
            api_key=api_key,
        )
        return ProviderDiscoveryResult(
            models=[provider_model_view(item) for item in models],
            warning=warning,
        )


class ProviderReferenceAdapter:
    def __init__(self, store: Any):
        self.store = store

    def runtime_ids_for_provider(self, provider_id: str) -> set[str]:
        return self.store.runtime_ids_for_provider(provider_id)

    def active_runtime_ids(self, runtime_ids: set[str] | None = None) -> set[str]:
        return self.store.active_runtime_ids(runtime_ids)

    def bump_runtime_revisions(self, runtime_ids: set[str]) -> None:
        self.store.bump_runtime_revisions(runtime_ids)


class ProviderRuntimeAdapter:
    def __init__(self, coordinator: Any):
        self.coordinator = coordinator

    async def invalidate_runtimes(self, runtime_ids: set[str]) -> None:
        await self.coordinator.runtime.invalidate_runtimes(runtime_ids)


class ShellApprovalAdapter:
    """把 WorkbenchStore 的 Shell 审批决策暴露为 application port。"""

    def __init__(self, store: Any, write_worker: Any | None = None):
        self.store = store
        self.write_worker = write_worker

    def pending(self, run_id: str) -> dict | None:
        return self.store.pending_shell_approval(run_id)

    async def decide(
        self,
        run_id: str,
        tool_call_id: str,
        decision: str,
        expected_action_hash: str,
    ) -> dict:
        def decide() -> dict:
            try:
                return self.store.decide_shell_approval_human(
                    run_id,
                    tool_call_id,
                    decision,
                    expected_action_hash,
                )
            except ShellApprovalError as exc:
                raise WorkbenchError(exc.code, str(exc), 409) from exc

        return await run_sqlite_write(self.write_worker, decide)


class RunAdmissionAdapter:
    def __init__(self, coordinator: Any):
        self.coordinator = coordinator

    def _result(self, admitted: Any, replay: bool) -> RunAdmissionResult:
        detailed = self.coordinator.store.get_run_with_attempts(admitted.id)
        return RunAdmissionResult(run=run_view(detailed), idempotent_replay=replay)

    async def admit(self, conversation_id: str, operation_id: str, message: str) -> RunAdmissionResult:
        try:
            admitted, replay = await self.coordinator.admit_run(conversation_id, operation_id, message)
        except SQLiteWriteSettledCancelled as exc:
            admitted, replay = exc.result
            exc.result = self._result(admitted, replay)
            raise
        return self._result(admitted, replay)

    def start(self, run_id: str, message: str) -> None:
        self.coordinator.start_run(run_id, message)


class RunControlAdapter:
    def __init__(self, coordinator: Any):
        self.coordinator = coordinator

    async def apply_control(self, command: RunControlCommand) -> dict:
        return await self.coordinator.apply_control(command)

    async def interrupt(self, run_id: str, attempt_id: str) -> None:
        await self.coordinator.interrupt(run_id, attempt_id)

    async def cancel(self, run_id: str, attempt_id: str | None = None) -> None:
        await self.coordinator.cancel(run_id, attempt_id)

    async def submit_input(self, conversation_id: str, command: ConversationInputCommand) -> dict:
        return await self.coordinator.submit_input(conversation_id, command)

    async def confirm_input(self, conversation_id: str, input_id: str) -> dict:
        return await self.coordinator.confirm_input(conversation_id, input_id)

    def input_capabilities(self, conversation_id: str) -> dict:
        return self.coordinator.input_capabilities(conversation_id)

    def inputs(self, conversation_id: str) -> list[dict]:
        return self.coordinator.inputs(conversation_id)

    async def resume(self, run_id: str, attempt_id: str | None) -> None:
        await self.coordinator.resume(run_id, attempt_id)

    async def retry(self, run_id: str, attempt_id: str | None = None) -> None:
        await self.coordinator.retry(run_id, attempt_id)

    async def settle_side_effect(self, run_id: str, effect_id: str, settlement: SideEffectSettlement) -> dict:
        return await self.coordinator.settle_side_effect(run_id, effect_id, settlement)

    async def settle_unknown(
        self,
        run_id: str,
        *,
        actor: str,
        result: str,
        note: str | None,
    ) -> None:
        await self.coordinator.settle_unknown(run_id, actor=actor, result=result, note=note)

    async def approve(
        self,
        run_id: str,
        decision: str,
        *,
        answer: str | None,
        expected_action_hash: str | None,
        expected_interrupt_id: str | None,
    ) -> None:
        await self.coordinator.approve(
            run_id,
            decision,
            answer=answer,
            expected_action_hash=expected_action_hash,
            expected_interrupt_id=expected_interrupt_id,
        )


class RunReaderAdapter:
    def __init__(self, store: Any):
        self.store = store

    def input_log_ids(self, conversation_id: str, input_id: str) -> dict[str, str]:
        receipt = self.store.input_receipt(conversation_id, input_id)
        return {
            "conversation_id": conversation_id,
            "operation_id": receipt["operation_id"],
            "run_id": receipt["target_run_id"],
            "attempt_id": receipt["target_attempt_id"],
        }

    def side_effect_log_ids(self, run_id: str, effect_id: str | None) -> dict[str, str]:
        return self.store.side_effect_log_ids(run_id, effect_id)

    def side_effects(self, run_id: str) -> list[dict]:
        return self.store.side_effects_for_run(run_id)

    def get(self, run_id: str) -> RunView:
        record = self.store.get_run_with_attempts(run_id)
        budget = self.store.get_run_budget(run_id)
        return run_view(record, budget=budget)


class RunEventStreamAdapter:
    def __init__(self, coordinator: Any):
        self.coordinator = coordinator

    def events(self, run_id: str, after: int):
        return self.coordinator.events(run_id, after)


class RunTraceAdapter:
    def __init__(self, store: Any):
        self.store = store

    def trace(self, run_id: str) -> RunTraceView:
        run = self.store.get_run(run_id)
        budget = self.store.get_run_budget(run_id)
        return run_trace_view(
            build_run_trace(
                run,
                list(self.store.durable_events(run_id, 0)),
                self.store.invocations_for_run(run_id),
                self.store.change_set_artifacts_for_run(run_id),
            ),
            budget=budget,
        )


class ArtifactAdapter:
    def __init__(self, store: Any):
        self.store = store

    def resolve(self, artifact_id: str, options: ArtifactRead | None = None) -> ArtifactFile | ArtifactBytes:
        options = options or ArtifactRead()
        with self.store.sessions() as session:
            item = session.get(ArtifactRecord, artifact_id)
            if item is None:
                raise WorkbenchError("artifact_not_found", "Artifact 不存在", 404)
            if item.root_kind == "execution_spool":
                return self._spool(session, item, options)
            if item.root_kind == "change_set_patch":
                return self._change_set_patch(session, item, options)
            if options.paged:
                raise WorkbenchError("artifact_range_invalid", "普通产物不支持字节分页", 416)
            file, info = open_artifact(self.store, item)
            return ArtifactFile(file, info, item.content_type, item.name)

    def _change_set_patch(self, session, item: ArtifactRecord, options: ArtifactRead) -> ArtifactBytes:
        try:
            root = authorized_change_set_patch_root(session, self.store.data_dir, item, options.conversation_id)
        except (WorkbenchError, ValueError) as exc:
            raise WorkbenchError("artifact_forbidden", "ChangeSet patch 不可读取", 403) from exc
        offset = options.offset if options.offset is not None else 0
        if offset > item.size:
            raise WorkbenchError("artifact_range_invalid", "偏移量超出已存储字节数", 416)
        limit = options.limit if options.limit is not None else (65536 if options.paged else None)
        try:
            content = ChangeSetPatchStore(root).read_verified(
                item.id,
                size=item.size,
                sha256=item.content_hash,
                offset=offset,
                limit=limit,
            )
        except FileNotFoundError as exc:
            limitations = (item.change_set_metadata or {}).get("limitations", [])
            if "finalize_failed" in limitations:
                raise WorkbenchError("artifact_unavailable", "ChangeSet 证据不可用", 409) from exc
            raise WorkbenchError("artifact_not_found", "ChangeSet patch 不存在", 404) from exc
        except ChangeSetPatchRangeError as exc:
            raise WorkbenchError("artifact_range_invalid", "分页范围无效", 416) from exc
        except (ValueError, OSError) as exc:
            raise WorkbenchError("artifact_forbidden", "ChangeSet patch 不可读取", 403) from exc
        return ArtifactBytes(content, "change_set.patch", item.size, "text/x-diff")

    def _spool(self, session, item: ArtifactRecord, options: ArtifactRead) -> ArtifactBytes:
        try:
            root = authorized_spool_root(session, self.store.data_dir, item, options.conversation_id)
        except (WorkbenchError, ValueError) as exc:
            raise WorkbenchError("artifact_forbidden", "执行输出不可读取", 403) from exc
        offset = options.offset if options.offset is not None else 0
        if offset > item.size:
            raise WorkbenchError("artifact_range_invalid", "偏移量超出已存储字节数", 416)
        limit = options.limit if options.limit is not None else (65536 if options.paged else None)
        try:
            if sys.platform != "linux":
                raise PermissionError("非 Linux 平台")
            content = ExecutionSpool(root, item.attempt_id).read_verified(
                item.id, size=item.size, sha256=item.content_hash, offset=offset, limit=limit
            )
        except (ValueError, OSError) as exc:
            raise WorkbenchError("artifact_forbidden", "执行输出不可读取", 403) from exc
        return ArtifactBytes(content, f"{item.stream}.bin", item.size)
