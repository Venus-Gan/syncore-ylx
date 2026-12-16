from __future__ import annotations

from fastapi import APIRouter, Request, Response

from api.dependencies import services
from domain.conversation_inputs import ConversationInputCommand
from schemas import (
    ActionRequest,
    ContextUsageDTO,
    ConversationCreate,
    ConversationDTO,
    ConversationInputCapabilities,
    ConversationInputCreate,
    ConversationInputReceipt,
    ConversationModelUpdate,
    ConversationNextCompositionUpdate,
    ConversationParticipantCreate,
    ConversationParticipantDTO,
    ConversationSnapshot,
    ConversationUpdate,
    RunCreate,
    RunCreateResult,
    WorkbenchErrorResponse,
)

list_router = APIRouter()
lifecycle_router = APIRouter()
run_router = APIRouter()
action_router = APIRouter()


@list_router.get("/workbench/conversations", response_model=list[ConversationDTO])
def conversations(
    request: Request,
    workspace_id: str | None = None,
    expert_owner_id: str | None = None,
    archived: bool = False,
):
    return services(request).conversations.list(workspace_id, expert_owner_id, archived)


@lifecycle_router.post("/workbench/conversations/{conversation_id}/archive", response_model=ConversationDTO)
async def archive_conversation(conversation_id: str, request: Request):
    return await services(request).conversation_commands.archive(conversation_id)


@lifecycle_router.get(
    "/workbench/conversations/{conversation_id}/participants",
    response_model=list[ConversationParticipantDTO],
)
def conversation_participants(conversation_id: str, request: Request):
    return services(request).conversations.participants(conversation_id)


@lifecycle_router.post(
    "/workbench/conversations/{conversation_id}/participants",
    response_model=ConversationParticipantDTO,
)
async def attach_conversation_participant(
    conversation_id: str,
    body: ConversationParticipantCreate,
    request: Request,
):
    return await services(request).conversation_commands.attach_participant(
        conversation_id,
        body.workspace_expert_id,
    )


@lifecycle_router.delete(
    "/workbench/conversations/{conversation_id}/participants/{workspace_expert_id}",
    status_code=204,
)
async def detach_conversation_participant(conversation_id: str, workspace_expert_id: str, request: Request):
    await services(request).conversation_commands.detach_participant(conversation_id, workspace_expert_id)
    return Response(status_code=204)


@lifecycle_router.patch(
    "/workbench/conversations/{conversation_id}/next-composition",
    response_model=ConversationDTO,
)
async def update_conversation_next_composition(
    conversation_id: str,
    body: ConversationNextCompositionUpdate,
    request: Request,
):
    return await services(request).conversation_commands.update_next_composition(
        conversation_id,
        body.primary_workspace_expert_id,
        body.participant_workspace_expert_ids,
    )


@lifecycle_router.post("/workbench/conversations/{conversation_id}/unarchive", response_model=ConversationDTO)
def unarchive_conversation(conversation_id: str, request: Request):
    return services(request).conversation_commands.unarchive(conversation_id)


@lifecycle_router.patch("/workbench/conversations/{conversation_id}", response_model=ConversationDTO)
def update_conversation(conversation_id: str, body: ConversationUpdate, request: Request):
    return services(request).conversation_commands.rename(conversation_id, body.title)


@lifecycle_router.get(
    "/workbench/conversations/{conversation_id}/context-usage",
    response_model=ContextUsageDTO,
)
async def conversation_context_usage(conversation_id: str, request: Request):
    return await services(request).conversations.context_usage(conversation_id)


@lifecycle_router.patch(
    "/workbench/conversations/{conversation_id}/model",
    response_model=ConversationDTO,
)
async def update_conversation_model(conversation_id: str, body: ConversationModelUpdate, request: Request):
    return await services(request).conversation_commands.update_model(
        conversation_id,
        body.provider_id,
        body.model,
        body.thinking,
        body.reasoning_level,
        "reasoning_level" in body.model_fields_set,
    )


@lifecycle_router.delete("/workbench/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, request: Request):
    await services(request).conversation_commands.delete(conversation_id)
    return Response(status_code=204)


@run_router.post("/workbench/conversations", response_model=ConversationDTO)
async def create_conversation(body: ConversationCreate, request: Request):
    return await services(request).conversation_commands.create(body.workspace_id, body.title)


@run_router.get("/workbench/conversations/{conversation_id}/snapshot", response_model=ConversationSnapshot)
def snapshot(conversation_id: str, request: Request):
    return services(request).conversations.snapshot(conversation_id)


@run_router.post(
    "/workbench/conversations/{conversation_id}/runs",
    response_model=RunCreateResult,
    status_code=202,
)
async def create_run(conversation_id: str, body: RunCreate, request: Request):
    return await services(request).run_commands.create(conversation_id, body.operation_id, body.message)


@run_router.post(
    "/workbench/conversations/{conversation_id}/inputs",
    response_model=ConversationInputReceipt,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409, 503)},
    status_code=202,
)
async def create_conversation_input(conversation_id: str, body: ConversationInputCreate, request: Request):
    request.state.log_ids = {
        "operation_id": body.operation_id,
        "conversation_id": conversation_id,
        "run_id": body.target_run_id,
        "attempt_id": body.target_attempt_id,
    }
    command = ConversationInputCommand(
        operation_id=body.operation_id,
        kind=body.kind,
        message=body.message,
        target_run_id=body.target_run_id,
        target_attempt_id=body.target_attempt_id,
        expected_run_seq=body.expected_run_seq,
        source=body.source,
    )
    return await services(request).run_commands.submit_input(conversation_id, command)


@run_router.get(
    "/workbench/conversations/{conversation_id}/inputs",
    response_model=list[ConversationInputReceipt],
    responses={404: {"model": WorkbenchErrorResponse}},
)
def conversation_inputs(conversation_id: str, request: Request):
    request.state.log_ids = {"conversation_id": conversation_id}
    return services(request).run_commands.inputs(conversation_id)


@run_router.get(
    "/workbench/conversations/{conversation_id}/inputs/capabilities",
    response_model=ConversationInputCapabilities,
    responses={404: {"model": WorkbenchErrorResponse}},
)
def conversation_input_capabilities(conversation_id: str, request: Request):
    request.state.log_ids = {"conversation_id": conversation_id}
    return services(request).run_commands.input_capabilities(conversation_id)


@run_router.post(
    "/workbench/conversations/{conversation_id}/inputs/{input_id}/confirm",
    response_model=ConversationInputReceipt,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409, 503)},
    status_code=202,
)
async def confirm_conversation_input(conversation_id: str, input_id: str, request: Request):
    use_cases = services(request)
    request.state.log_ids = use_cases.runs.input_log_ids(conversation_id, input_id)
    return await use_cases.run_commands.confirm_input(conversation_id, input_id)


@action_router.post(
    "/workbench/conversations/{conversation_id}/actions",
    response_model=RunCreateResult,
    status_code=202,
)
async def action(conversation_id: str, body: ActionRequest, request: Request):
    return await services(request).run_commands.action(conversation_id, body.operation_id, body.action)
