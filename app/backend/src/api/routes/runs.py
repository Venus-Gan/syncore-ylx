from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from api.dependencies import services
from api.sse import event_stream
from domain.side_effect import SideEffectSettlement
from schemas import (
    ApprovalRequest,
    ResumeRequest,
    RunControlRequest,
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
    response_model=RunDTO,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409)},
)
async def interrupt(run_id: str, request: Request, body: RunControlRequest):
    use_cases = services(request)
    await use_cases.run_commands.interrupt(run_id, _control_target(request, run_id, body))
    return use_cases.runs.get(run_id)


@router.post(
    "/workbench/runs/{run_id}/cancel",
    response_model=RunDTO,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409)},
)
async def cancel(run_id: str, request: Request, body: RunControlRequest | None = None):
    use_cases = services(request)
    target = _control_target(request, run_id, body)
    await use_cases.run_commands.cancel(run_id, target)
    return use_cases.runs.get(run_id)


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
    response_model=RunDTO,
    status_code=202,
    responses={status: {"model": WorkbenchErrorResponse} for status in (404, 409)},
)
async def retry(run_id: str, request: Request, body: RunControlRequest | None = None):
    use_cases = services(request)
    target = _control_target(request, run_id, body)
    await use_cases.run_commands.retry(run_id, target)
    return use_cases.runs.get(run_id)


def _control_target(request: Request, run_id: str, body: RunControlRequest | None) -> str:
    # 旧客户端无请求体时也在第一次等待前固定目标，日志只使用 Host 身份。
    run = services(request).runs.get(run_id)
    latest = run.attempts[-1].id
    request.state.log_ids = {
        "run_id": run.id,
        "attempt_id": latest,
        "operation_id": run.operation_id,
        "conversation_id": run.conversation_id,
    }
    return body.attempt_id if body else latest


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
