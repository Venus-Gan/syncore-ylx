from __future__ import annotations

from fastapi import APIRouter, Query, Request

from api.dependencies import services
from api.sse import event_stream
from errors import ValidationError
from schemas import ApprovalRequest, RunDTO, RunTraceDTO, UnknownSideEffectSettlementRequest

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


@router.post("/workbench/runs/{run_id}/cancel", response_model=RunDTO)
async def cancel(run_id: str, request: Request):
    use_cases = services(request)
    await use_cases.run_commands.cancel(run_id)
    return use_cases.runs.get(run_id)


@router.post("/workbench/runs/{run_id}/retry", response_model=RunDTO, status_code=202)
async def retry(run_id: str, request: Request):
    use_cases = services(request)
    await use_cases.run_commands.retry(run_id)
    return use_cases.runs.get(run_id)


@router.post("/workbench/runs/{run_id}/settle-unknown", response_model=RunDTO)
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
    shell = use_cases.store.pending_shell_approval(run_id)
    if shell is not None:
        if body.decision not in ("approve", "reject"):
            raise ValidationError("shell_approval_decision_invalid", "Shell 审批只支持 approve/reject")
        if not body.expected_action_hash:
            raise ValidationError("shell_approval_hash_required", "Shell 审批必须携带 expected_action_hash")
        use_cases.store.decide_shell_approval_human(
            run_id,
            shell["tool_call_id"],
            body.decision,
            body.expected_action_hash,
        )
        # Shell 决策已绑定并 claim/cancel；通用 Approval 只负责恢复运行。
        await use_cases.run_commands.approve(
            run_id,
            body.decision,
            answer=None,
            expected_action_hash=None,
            expected_interrupt_id=None,
        )
        return use_cases.runs.get(run_id)
    await use_cases.run_commands.approve(
        run_id,
        body.decision,
        answer=body.answer,
        expected_action_hash=body.expected_action_hash,
        expected_interrupt_id=body.interrupt_id,
    )
    return use_cases.runs.get(run_id)
