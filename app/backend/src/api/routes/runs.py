from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request

from api.dependencies import services
from api.sse import event_stream
from domain.conversation_inputs import RunControlCommand
from domain.side_effect import SideEffectSettlement
from schemas import (
    ApprovalRequest,
    ResumeRequest,
    RunControlRequest,
    RunControlResult,
    RunDTO,
    RunTraceDTO,
    SideEffectDTO,
    UnknownSideEffectSettlementRequest,
    WorkbenchErrorResponse,
)

trace_router = APIRouter()
router = APIRouter()


@trace_router.get("/workbench/runs/{run_id}/trace", response_model=RunTraceDTO)
def run_trace(run_id: str, request: Request):
    return services(request).runs.trace(run_id)


@router.get("/workbench/runs/{run_id}", response_model=RunDTO)
def get_run(run_id: str, request: Request):
    return services(request).runs.get(run_id)


@router.get("/workbench/runs/{run_id}/events")
async def events(run_id: str, request: Request, after: int = Query(default=0, ge=0)):
    return event_stream(request, services(request).runs.events(run_id, after))


@router.post(
    "/workbench/runs/{run_id}/interrupt",
    response_model=RunControlResult,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409, 503)},
)
async def interrupt(run_id: str, request: Request, body: RunControlRequest):
    return await _apply_control(request, run_id, "interrupt", body)


@router.post(
    "/workbench/runs/{run_id}/cancel",
    response_model=RunControlResult,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409, 503)},
)
async def cancel(run_id: str, request: Request, body: RunControlRequest | None = None):
    return await _apply_control(request, run_id, "cancel", body)


@router.post(
    "/workbench/runs/{run_id}/resume",
    response_model=RunDTO,
    status_code=202,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409, 503)},
)
async def resume(run_id: str, request: Request, body: ResumeRequest | None = None):
    use_cases = services(request)
    request.state.log_ids = use_cases.runs.side_effect_log_ids(run_id, None)
    await use_cases.run_commands.resume(run_id, body.attempt_id if body else None)
    run = use_cases.runs.get(run_id)
    request.state.log_ids["attempt_id"] = run.active_attempt_id
    return run


@router.post(
    "/workbench/runs/{run_id}/retry",
    response_model=RunControlResult,
    status_code=202,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409, 503)},
)
async def retry(run_id: str, request: Request, body: RunControlRequest | None = None):
    return await _apply_control(request, run_id, "retry", body)


async def _apply_control(request: Request, run_id: str, kind: str, body: RunControlRequest | None):
    use_cases = services(request)
    run, target = use_cases.runs.control_target(run_id, body.attempt_id if body else None)
    command = RunControlCommand(
        operation_id=(body.operation_id if body else None) or "op_" + uuid4().hex,
        kind=kind,
        target_run_id=run.id,
        target_attempt_id=target,
        expected_run_seq=body.expected_run_seq if body else None,
        source=body.source if body else "legacy",
    )
    request.state.log_ids = {
        "run_id": run.id,
        "attempt_id": target,
        "operation_id": command.operation_id,
        "conversation_id": run.conversation_id,
    }
    receipt = await use_cases.run_commands.apply_control(command)
    return {**RunDTO.model_validate(use_cases.runs.get(run_id)).model_dump(), "control_receipt": receipt}


def _bind_side_effect_log_ids(request: Request, run_id: str) -> None:
    request.state.log_ids = services(request).runs.side_effect_log_ids(run_id, request.path_params.get("effect_id"))


_SETTLEMENT_ERRORS = {
    404: {"model": WorkbenchErrorResponse, "description": "Run 或所属调用不存在"},
    409: {"model": WorkbenchErrorResponse, "description": "Run 或调用当前不可对账"},
    422: {
        "description": "业务校验失败或请求体格式错误",
        "content": {
            "application/json": {
                "schema": {
                    "anyOf": [
                        {"$ref": "#/components/schemas/WorkbenchErrorResponse"},
                        {"$ref": "#/components/schemas/HTTPValidationError"},
                    ]
                }
            }
        },
    },
}


@router.get(
    "/workbench/runs/{run_id}/side-effects",
    response_model=list[SideEffectDTO],
    dependencies=[Depends(_bind_side_effect_log_ids)],
    responses={404: _SETTLEMENT_ERRORS[404]},
)
def list_side_effects(run_id: str, request: Request):
    return services(request).runs.side_effects(run_id)


@router.post(
    "/workbench/runs/{run_id}/side-effects/{effect_id}/settle",
    response_model=SideEffectDTO,
    dependencies=[Depends(_bind_side_effect_log_ids)],
    responses=_SETTLEMENT_ERRORS,
)
async def settle_side_effect(run_id: str, effect_id: str, body: UnknownSideEffectSettlementRequest, request: Request):
    return await services(request).run_commands.settle_side_effect(
        run_id,
        effect_id,
        SideEffectSettlement(body.actor, body.result, body.note),
    )


@router.post("/workbench/runs/{run_id}/settle-unknown", response_model=RunDTO, responses=_SETTLEMENT_ERRORS)
async def settle_unknown(run_id: str, body: UnknownSideEffectSettlementRequest, request: Request):
    use_cases = services(request)
    await use_cases.run_commands.settle_unknown(
        run_id,
        actor=body.actor,
        result=body.result,
        note=body.note,
    )
    return use_cases.runs.get(run_id)


@router.post("/workbench/runs/{run_id}/approval", response_model=RunDTO)
async def approval(run_id: str, body: ApprovalRequest, request: Request):
    use_cases = services(request)
    await use_cases.run_commands.approve(
        run_id,
        body.decision,
        answer=body.answer,
        expected_action_hash=body.expected_action_hash,
        expected_interrupt_id=body.interrupt_id,
    )
    return use_cases.runs.get(run_id)
