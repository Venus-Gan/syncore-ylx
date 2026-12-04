from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RunStatus = Literal[
    "pending",
    "running",
    "waiting_for_approval",
    "cancelling",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
]


class WorkspaceDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    root_path: str
    kind: str
    last_opened_at: str
    created_at: str
    updated_at: str


class ProfileDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    kind: str
    name: str
    model: str
    prompt: str
    workspace: str
    agent_home: str
    created_at: str
    updated_at: str


class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    prompt: str | None = Field(default=None, min_length=1)


class ConversationDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    profile_id: str
    workspace_id: str
    title: str
    created_at: str
    updated_at: str


class ConversationCreate(BaseModel):
    title: str = Field(default="新的会话", min_length=1, max_length=200)
    workspace_id: str | None = None


class RunDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    operation_id: str
    status: RunStatus
    seq: int
    error: str | None
    created_at: str
    updated_at: str


class MessageDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    run_id: str | None
    role: str
    content: str
    status: str
    created_at: str


class A2UIDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    conversation_id: str
    run_id: str
    surface_id: str
    payload: dict[str, Any]
    created_at: str


class ArtifactDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    profile_id: str
    run_id: str
    name: str
    relative_path: str
    content_type: str
    size: int
    created_at: str


class RunCreate(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    operation_id: str = Field(min_length=8, max_length=120)


class RunCreateResult(BaseModel):
    run: RunDTO
    idempotent_replay: bool = False


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]


class ActionRequest(BaseModel):
    operation_id: str = Field(min_length=8, max_length=120)
    action: dict[str, Any]


class ApprovalDTO(BaseModel):
    approval_id: str
    title: str
    description: str
    action: str


class ConversationSnapshot(BaseModel):
    profile: ProfileDTO
    conversation: ConversationDTO
    runs: list[RunDTO]
    messages: list[MessageDTO]
    a2ui_messages: list[A2UIDTO]
    artifacts: list[ArtifactDTO]
    active_run_id: str | None
    last_seq: int
    draft: str = ""
    approval: ApprovalDTO | None = None


class BootstrapResponse(BaseModel):
    workspaces: list[WorkspaceDTO]
    current_workspace_id: str
    profiles: list[ProfileDTO]
    conversations: list[ConversationDTO]
    snapshot: ConversationSnapshot
    runtime: str
    model: str


class ErrorPayload(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = {}
