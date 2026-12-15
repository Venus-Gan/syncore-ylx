"""组合根构建的唯一应用服务集合；每个字段是资源用例，不是跨资源 God service。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from application.artifacts.use_cases import ArtifactDownloads
from application.conversations.use_cases import ConversationCommands, ConversationQueries
from application.experts.use_cases import ExpertCommands, ExpertQueries
from application.memory_commits.use_cases import MemoryCommitCommands, MemoryCommitQueries
from application.providers.use_cases import ProviderCommands, ProviderQueries
from application.runs.api_use_cases import RunCommands, RunQueries
from application.workbench.use_cases import ArchiveQueries, BootstrapQueries
from application.workspace_experts.use_cases import (
    WorkspaceExpertCommands,
    WorkspaceExpertQueries,
)
from application.workspaces.use_cases import WorkspaceCommands, WorkspaceQueries
from composition.adapters import (
    ArtifactAdapter,
    ConversationExpertsAdapter,
    ConversationRuntimeAdapter,
    ConversationStoreAdapter,
    ExpertRuntimeAdapter,
    ExpertStoreAdapter,
    MemoryCommitStoreAdapter,
    ProviderBindingAdapter,
    ProviderCatalogAdapter,
    ProviderReferenceAdapter,
    ProviderRuntimeAdapter,
    ProviderWriterAdapter,
    RunAdmissionAdapter,
    RunControlAdapter,
    RunEventStreamAdapter,
    RunReaderAdapter,
    RunTraceAdapter,
    ShellApprovalAdapter,
    SpoolCleanupAdapter,
    WorkspaceDirectoryAdapter,
    WorkspaceExpertRuntimeAdapter,
    WorkspaceExpertStoreAdapter,
    WorkspaceStoreAdapter,
)
from composition.change_set import HostChangeSetManager
from composition.host_shell import HostShellExecutor
from execution.bwrap import BwrapExecutionBackend
from persistence.expert_service import ExpertService
from persistence.memory_commit_service import MemoryCommitService
from persistence.workspace_expert_service import WorkspaceExpertService


@dataclass(frozen=True)
class ApplicationServices:
    bootstrap: BootstrapQueries
    archives: ArchiveQueries
    workspaces: WorkspaceQueries
    workspace_commands: WorkspaceCommands
    experts: ExpertQueries
    expert_commands: ExpertCommands
    workspace_experts: WorkspaceExpertQueries
    workspace_expert_commands: WorkspaceExpertCommands
    memory_commits: MemoryCommitQueries
    memory_commit_commands: MemoryCommitCommands
    conversations: ConversationQueries
    conversation_commands: ConversationCommands
    providers: ProviderQueries
    provider_commands: ProviderCommands
    runs: RunQueries
    run_commands: RunCommands
    artifacts: ArtifactDownloads


def build_services(
    *,
    store: Any,
    workspaces: Any,
    conversations: Any,
    providers: Any,
    secret_store: Any,
    coordinator: Any,
    settings: Any,
    expert_lifecycle: ExpertService | None = None,
    workspace_expert_lifecycle: WorkspaceExpertService | None = None,
    sqlite_write_worker: Any | None = None,
) -> ApplicationServices:
    change_sets = HostChangeSetManager(store, write_worker=sqlite_write_worker)
    coordinator.attach_change_sets(change_sets)
    shell = HostShellExecutor(
        store,
        lambda grant: BwrapExecutionBackend(toolchain=grant, require_toolchain=True),
        coordinator.journal,
        change_sets=change_sets,
        write_worker=sqlite_write_worker,
    )
    shell_binder = getattr(getattr(coordinator, "runtime", None), "bind_shell_backend", None)
    if callable(shell_binder):
        shell_binder(shell)
    workspace_store = WorkspaceStoreAdapter(workspaces, store)
    spool_cleanup = SpoolCleanupAdapter(store)
    lifecycle = expert_lifecycle or ExpertService(store.sessions, settings.data_dir, settings.openai_model)
    expert_store = ExpertStoreAdapter(store, lifecycle)
    instance_lifecycle = workspace_expert_lifecycle or WorkspaceExpertService(
        store.sessions,
        settings.data_dir,
    )
    lifecycle.cleanup_pending()
    instance_lifecycle.cleanup_pending()
    workspace_expert_store = WorkspaceExpertStoreAdapter(instance_lifecycle)
    memory_commit_store = MemoryCommitStoreAdapter(MemoryCommitService(store.sessions))
    conversation_store = ConversationStoreAdapter(store, conversations, coordinator)
    conversation_experts = ConversationExpertsAdapter(store)
    conversation_runtime = ConversationRuntimeAdapter(coordinator)
    binding = ProviderBindingAdapter(providers)
    provider_catalog = ProviderCatalogAdapter(providers, secret_store)
    provider_writer = ProviderWriterAdapter(providers)
    provider_references = ProviderReferenceAdapter(store)
    provider_runtime = ProviderRuntimeAdapter(coordinator)

    return ApplicationServices(
        bootstrap=BootstrapQueries(
            workspace_store,
            expert_store,
            conversation_store,
            conversation_store,
            provider_catalog,
            settings.runtime,
        ),
        archives=ArchiveQueries(workspace_store, conversation_store),
        workspaces=WorkspaceQueries(workspace_store),
        workspace_commands=WorkspaceCommands(
            workspace_store,
            workspace_store,
            WorkspaceDirectoryAdapter(),
            workspace_store,
            spool_cleanup,
            coordinator,
            binding,
            settings.openai_model,
            write_worker=sqlite_write_worker,
        ),
        experts=ExpertQueries(expert_store),
        expert_commands=ExpertCommands(
            expert_store,
            expert_store,
            ExpertRuntimeAdapter(coordinator, store),
            binding,
            coordinator,
            settings.openai_model,
            write_worker=sqlite_write_worker,
        ),
        workspace_experts=WorkspaceExpertQueries(workspace_expert_store),
        workspace_expert_commands=WorkspaceExpertCommands(
            workspace_expert_store,
            WorkspaceExpertRuntimeAdapter(coordinator),
            coordinator,
            write_worker=sqlite_write_worker,
        ),
        memory_commits=MemoryCommitQueries(memory_commit_store),
        memory_commit_commands=MemoryCommitCommands(memory_commit_store),
        conversations=ConversationQueries(conversation_store, conversation_experts, conversation_runtime),
        conversation_commands=ConversationCommands(
            conversation_store,
            conversation_store,
            conversation_experts,
            conversation_runtime,
            binding,
            spool_cleanup,
            coordinator,
            write_worker=sqlite_write_worker,
        ),
        providers=ProviderQueries(provider_catalog),
        provider_commands=ProviderCommands(
            provider_catalog,
            provider_writer,
            provider_references,
            provider_runtime,
            coordinator,
            write_worker=sqlite_write_worker,
        ),
        runs=RunQueries(
            RunReaderAdapter(store),
            RunEventStreamAdapter(coordinator),
            RunTraceAdapter(store),
        ),
        run_commands=RunCommands(
            RunAdmissionAdapter(coordinator),
            RunControlAdapter(coordinator),
            ShellApprovalAdapter(store, sqlite_write_worker),
        ),
        artifacts=ArtifactDownloads(ArtifactAdapter(store)),
    )
