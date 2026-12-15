"""Run 级 ChangeSet 生命周期与 Artifact 持久化；由 composition 注入 application loop。"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from domain.change_set import ChangeSet, ChangeSetLimitation
from domain.execution import ExecutionRequest
from execution.change_set import ChangeSetRecorder
from execution.change_set_store import ChangeSetPatchStore

logger = logging.getLogger("syncore.workbench.change_set")
_DEFAULT_MAX_PATCH_BYTES = 8 * 1024 * 1024


class _State:
    def __init__(self, recorder: ChangeSetRecorder, baseline, attempt_id: str, request: ExecutionRequest):
        self.recorder = recorder
        self.baseline = baseline
        self.attempt_id = attempt_id
        self.latest = request


class HostChangeSetManager:
    """一个 Host 进程内的 Run 级管理器；跨进程不恢复基线，终态写 incomplete。"""

    def __init__(self, store: Any, *, max_patch_bytes: int = _DEFAULT_MAX_PATCH_BYTES):
        if isinstance(max_patch_bytes, bool) or not isinstance(max_patch_bytes, int) or max_patch_bytes < 0:
            raise ValueError("max_patch_bytes 必须是非负整数")
        self.store = store
        self.max_patch_bytes = max_patch_bytes
        self._states: dict[str, _State] = {}
        self._lock = asyncio.Lock()

    async def ensure_baseline(self, request: ExecutionRequest) -> None:
        async with self._lock:
            state = self._states.get(request.run_id)
            if state is not None:
                if state.attempt_id != request.attempt_id:
                    raise RuntimeError("ChangeSet 不允许跨 Attempt 复用基线")
                state.latest = request
                return
            recorder = ChangeSetRecorder(request.scope, max_patch_bytes=self.max_patch_bytes)
            baseline = await recorder.begin(
                run_id=request.run_id,
                attempt_id=request.attempt_id,
                execution_id=request.execution_id,
            )
            self._states[request.run_id] = _State(recorder, baseline, request.attempt_id, request)

    async def finalize_run(self, run: Any, attempt_id: str, outcome: str) -> None:
        async with self._lock:
            state = self._states.pop(run.id, None)
            if state is None:
                activity = self.store.last_shell_start(run.id, attempt_id)
                if activity is None:
                    return
                change_set = _incomplete(
                    run.id,
                    attempt_id,
                    str(activity.get("execution_id") or ""),
                    "baseline_lost",
                )
                await self._persist(
                    run,
                    change_set,
                    attempt_id=attempt_id,
                    execution_id=str(activity.get("execution_id") or ""),
                    tool_call_id=str(activity.get("tool_call_id") or ""),
                    attempts=(),
                    outcome=outcome,
                    home=None,
                )
                return

            final_set: ChangeSet | None = None
            attempts: tuple[ChangeSet, ...] = ()
            finished: ChangeSet | None = None
            try:
                finished = await state.recorder.finish(state.baseline)
                series = await state.recorder.aggregate(run.id)
                final_set = series.aggregate
                attempts = series.attempts
            except Exception:
                logger.exception("ChangeSet finish failed", extra={"event": "change_set.finalize_failed"})
                final_set = finished or _incomplete(
                    run.id,
                    state.attempt_id,
                    state.latest.execution_id,
                    "finalize_failed",
                )
                if finished is not None:
                    attempts = (finished,)
            try:
                await self._persist(
                    run,
                    final_set,
                    attempt_id=state.attempt_id,
                    execution_id=state.latest.execution_id,
                    tool_call_id=state.latest.tool_call_id,
                    attempts=attempts,
                    outcome=outcome,
                    home=state.latest.scope.runtime_home,
                )
            finally:
                try:
                    await state.recorder.close()
                except Exception:
                    logger.exception("ChangeSet scratch cleanup failed", extra={"event": "change_set.cleanup_failed"})

    async def _persist(
        self,
        run: Any,
        change_set: ChangeSet,
        *,
        attempt_id: str,
        execution_id: str,
        tool_call_id: str,
        attempts: tuple[ChangeSet, ...],
        outcome: str,
        home: Any,
    ) -> None:
        if home is None:
            try:
                home = self.store.change_set_runtime_home(run.id, attempt_id)
            except Exception:
                logger.exception("ChangeSet runtime home missing", extra={"event": "change_set.home_missing"})
                return
        if self.store.change_set_artifact(run.id, attempt_id) is not None:
            return
        artifact_id = hashlib.sha256(f"{run.id}:{attempt_id}".encode()).hexdigest()[:32]
        try:
            size, sha256 = await asyncio.to_thread(
                ChangeSetPatchStore(home / "change_set_patch").write,
                artifact_id,
                change_set.patch,
            )
        except Exception:
            logger.exception("ChangeSet patch write failed", extra={"event": "change_set.patch_write_failed"})
            return
        metadata = _metadata(change_set, run.id, attempt_id, execution_id, tool_call_id, attempts, outcome)
        try:
            self.store.save_change_set_patch(
                run,
                artifact_id=artifact_id,
                attempt_id=attempt_id,
                execution_id=execution_id,
                tool_call_id=tool_call_id,
                size=size,
                content_hash=sha256,
                metadata=metadata,
            )
        except Exception:
            logger.exception("ChangeSet artifact registration failed", extra={"event": "change_set.artifact_failed"})
            with contextlib.suppress(Exception):
                ChangeSetPatchStore(home / "change_set_patch").delete(artifact_id)


def _metadata(
    change_set: ChangeSet,
    run_id: str,
    attempt_id: str,
    execution_id: str,
    tool_call_id: str,
    attempts: tuple[ChangeSet, ...],
    outcome: str,
) -> dict:
    return {
        "schema_version": 1,
        "change_set_id": change_set.change_set_id,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "execution_id": execution_id,
        "tool_call_id": tool_call_id,
        "baseline_kind": change_set.baseline_kind,
        "baseline_digest": change_set.baseline_digest,
        "baseline_created_at": change_set.baseline_created_at,
        "complete": change_set.complete,
        "limitations": list(change_set.limitations),
        "files": [asdict(item) for item in change_set.files],
        "summary": asdict(change_set.summary),
        "patch_sha256": change_set.patch_sha256,
        "patch_size": len(change_set.patch),
        "outcome": outcome,
        "attempts": [
            {
                "attempt_id": item.attempt_id,
                "change_set_id": item.change_set_id,
                "complete": item.complete,
                "files": [asdict(file) for file in item.files],
            }
            for item in attempts
        ],
    }


def _incomplete(
    run_id: str,
    attempt_id: str,
    execution_id: str,
    limitation: ChangeSetLimitation,
) -> ChangeSet:
    now = datetime.now(UTC).isoformat()
    return ChangeSet(
        change_set_id=uuid4().hex,
        run_id=run_id,
        attempt_id=attempt_id,
        execution_id=execution_id or "unknown",
        baseline_kind="unavailable",
        baseline_digest="",
        baseline_created_at=now,
        files=(),
        complete=False,
        limitations=(limitation,),
        patch=b"",
        patch_sha256=hashlib.sha256(b"").hexdigest(),
    )
