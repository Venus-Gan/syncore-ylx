import type {components, SyncoreWorkbenchRunEvent} from '@syncore-ylx/contracts';

export type Workspace = components['schemas']['WorkspaceDTO'];
export type Expert = components['schemas']['ExpertDTO'];
export type ExpertCreate = components['schemas']['ExpertCreate'];
export type ExpertUpdate = components['schemas']['ExpertUpdate'];
export type ExpertConversationCreate = components['schemas']['ExpertConversationCreate'];
export type WorkspaceRuntimeConfig = components['schemas']['WorkspaceRuntimeConfigDTO'];
export type WorkspaceRuntimeConfigUpdate = components['schemas']['WorkspaceRuntimeConfigUpdate'];
export type Conversation = components['schemas']['ConversationDTO'];
export type ContextUsage = components['schemas']['ContextUsageDTO'];
export type Run = components['schemas']['RunDTO'];
export type RunAttempt = components['schemas']['RunAttemptDTO'];
export type ExecutionSnapshot = components['schemas']['ExecutionSnapshotDTO'];
export type RunStatus = Run['status'];
export type RunTrace = components['schemas']['RunTraceDTO'];
export type RunTraceStep = components['schemas']['RunTraceStepDTO'];
export type Message = components['schemas']['MessageDTO'];
export type A2uiRecord = components['schemas']['A2UIDTO'];
export type Artifact = components['schemas']['ArtifactDTO'];
export type Snapshot = components['schemas']['ConversationSnapshot'];
export type ConversationOwner = components['schemas']['ConversationOwnerDTO'];
export type Bootstrap = components['schemas']['BootstrapResponse'];
export type Archive = components['schemas']['ArchiveDTO'];
export type RunEventType = SyncoreWorkbenchRunEvent['type'];
export type RunEvent<T = Record<string, unknown>> = Omit<SyncoreWorkbenchRunEvent, 'payload'> & {
  payload: T;
};

export type ApprovalPayload = components['schemas']['ApprovalDTO'];
export type ApprovalRequest = components['schemas']['ApprovalRequest'];
export type Provider = components['schemas']['ProviderDTO'];
export type ProviderModel = components['schemas']['ProviderModelDTO'];
export type ProviderPreset = components['schemas']['ProviderPresetDTO'];
export type ProviderProtocol = Provider['protocol'];
export type CredentialStatus = components['schemas']['CredentialStatus'];
export type DiscoverModelsRequest = components['schemas']['DiscoverModelsRequest'];
export type DiscoverModelsResponse = components['schemas']['DiscoverModelsResponse'];
export type SecretStoreStatus = components['schemas']['SecretStoreStatusDTO'];
