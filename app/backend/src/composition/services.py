"""组合根构建的唯一应用服务集合；每个字段是资源用例，不是跨资源 God service。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from application.artifacts.use_cases import ArtifactDownloads
from application.conversations.use_cases import ConversationCommands, ConversationQueries
from application.profiles.use_cases import ProfileCommands, ProfileQueries
from application.providers.use_cases import ProviderCommands, ProviderQueries
from application.runs.api_use_cases import RunCommands, RunQueries
from application.workbench.use_cases import ArchiveQueries, BootstrapQueries
from application.workspaces.use_cases import WorkspaceCommands, WorkspaceQueries
from composition.adapters import (
    ArtifactAdapter,
    ConversationProfilesAdapter,
    ConversationRuntimeAdapter,
    ConversationStoreAdapter,
    ProfileRuntimeAdapter,
    ProfileStoreAdapter,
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
    WorkspaceDirectoryAdapter,
    WorkspaceStoreAdapter,
)


@dataclass(frozen=True)
class ApplicationServices:
    bootstrap: BootstrapQueries
    archives: ArchiveQueries
    workspaces: WorkspaceQueries
    workspace_commands: WorkspaceCommands
    profiles: ProfileQueries
    profile_commands: ProfileCommands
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
) -> ApplicationServices:
    workspace_store = WorkspaceStoreAdapter(workspaces, store)
    profile_store = ProfileStoreAdapter(store)
    conversation_store = ConversationStoreAdapter(store, conversations, coordinator)
    conversation_profiles = ConversationProfilesAdapter(store)
    conversation_runtime = ConversationRuntimeAdapter(coordinator)
    binding = ProviderBindingAdapter(providers)
    provider_catalog = ProviderCatalogAdapter(providers, secret_store)
    provider_writer = ProviderWriterAdapter(providers)
    provider_references = ProviderReferenceAdapter(store)
    provider_runtime = ProviderRuntimeAdapter(coordinator)

    return ApplicationServices(
        bootstrap=BootstrapQueries(
            workspace_store,
            profile_store,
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
            coordinator,
            binding,
            settings.openai_model,
        ),
        profiles=ProfileQueries(profile_store),
        profile_commands=ProfileCommands(
            profile_store,
            profile_store,
            ProfileRuntimeAdapter(coordinator),
            binding,
            coordinator,
            settings.openai_model,
        ),
        conversations=ConversationQueries(conversation_store, conversation_profiles, conversation_runtime),
        conversation_commands=ConversationCommands(
            conversation_store,
            conversation_store,
            conversation_profiles,
            conversation_runtime,
            binding,
            coordinator,
        ),
        providers=ProviderQueries(provider_catalog),
        provider_commands=ProviderCommands(
            provider_catalog,
            provider_writer,
            provider_references,
            provider_runtime,
            coordinator,
        ),
        runs=RunQueries(
            RunReaderAdapter(store),
            RunEventStreamAdapter(coordinator),
            RunTraceAdapter(store),
        ),
        run_commands=RunCommands(
            RunAdmissionAdapter(coordinator),
            RunControlAdapter(coordinator),
        ),
        artifacts=ArtifactDownloads(ArtifactAdapter(store)),
    )
