"""Run 级 ChangeSet 生命周期与 Artifact 持久化；由 composition 注入 application loop。"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from application.runs.change_set import ChangeSetRun
from application.sqlite_write_worker import SQLiteWriteWorker, run_sqlite_write
from domain.change_set import ChangeSet, ChangeSetLimitation
from domain.execution import ExecutionRequest
from execution.change_set import ChangeSetBaseline, ChangeSetRecorder
from execution.change_set_store import ChangeSetPatchStore

logger = logging.getLogger("syncore.workbench.change_set")
_DEFAULT_MAX_PATCH_BYTES = 8 * 1024 * 1024
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class _State:
    def __init__(self, recorder: ChangeSetRecorder, baseline: ChangeSetBaseline, request: ExecutionRequest):
        self.recorder = recorder
        self.baseline = baseline
        self.baseline_attempt_id = request.attempt_id
        self.latest = request
        self.execution_started = False
        self.prior_attempts: tuple[dict, ...] = ()
        self.prior_limitations: tuple[str, ...] = ()
        self.prior_evidence = False
        self.closed_attempts: set[str] = set()


class HostChangeSetManager:
    """一个 Host 进程内的 Run 级管理器；Recorder 跨 retry 保留到 Host 关闭。"""

    def __init__(
        self,
        store: Any,
        *,
        max_patch_bytes: int = _DEFAULT_MAX_PATCH_BYTES,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        if isinstance(max_patch_bytes, bool) or not isinstance(max_patch_bytes, int) or max_patch_bytes < 0:
            raise ValueError("max_patch_bytes 必须是非负整数")
        self.store = store
        self.max_patch_bytes = max_patch_bytes
        self.write_worker = write_worker
        self._states: dict[str, _State] = {}
        self._lock = asyncio.Lock()

    async def ensure_baseline(self, request: ExecutionRequest) -> None:
        async with self._lock:
            state = self._states.get(request.run_id)
            if state is None:
                recorder = ChangeSetRecorder(request.scope, max_patch_bytes=self.max_patch_bytes)
                try:
                    baseline = await recorder.begin(
                        run_id=request.run_id,
                        attempt_id=request.attempt_id,
                        execution_id=request.execution_id,
                    )
                except BaseException:
                    await _close_quietly(recorder)
                    raise
                state = _State(recorder, baseline, request)
                state.prior_attempts, state.prior_limitations, state.prior_evidence = self._load_prior(request.run_id)
                self._states[request.run_id] = state
                return
            if state.baseline is not None:
                if state.baseline_attempt_id == request.attempt_id:
                    return
                raise RuntimeError("change_set_attempt_pending")
            if request.attempt_id in state.closed_attempts:
                raise RuntimeError("change_set_attempt_closed")
            baseline = await state.recorder.begin(
                run_id=request.run_id,
                attempt_id=request.attempt_id,
                execution_id=request.execution_id,
            )
            state.baseline = baseline
            state.baseline_attempt_id = request.attempt_id
            state.execution_started = False

    def _load_prior(self, run_id: str) -> tuple[tuple[dict, ...], tuple[str, ...], bool]:
        artifacts = self.store.change_set_artifacts_for_run(run_id)
        if not artifacts:
            return (), (), False
        attempts: list[dict] = []
        limitations: list[str] = []
        for item in artifacts:
            metadata = item.change_set_metadata
            if not isinstance(metadata, dict):
                continue
            attempts.extend(entry for entry in metadata.get("attempts") or [] if isinstance(entry, dict))
            limitations.extend(entry for entry in metadata.get("limitations") or [] if isinstance(entry, str))
        return tuple(attempts), tuple(dict.fromkeys(limitations)), True

    async def mark_execution_started(self, request: ExecutionRequest) -> None:
        async with self._lock:
            state = self._states.get(request.run_id)
            if state is not None and state.baseline_attempt_id == request.attempt_id:
                state.latest = request
                state.execution_started = True

    async def discard_baseline(self, request: ExecutionRequest) -> None:
        """审批消费或 spawn 前失败时丢弃当前 Attempt 的未消费基线。"""
        async with self._lock:
            state = self._states.get(request.run_id)
            if state is None or state.baseline is None:
                return
            if state.baseline_attempt_id != request.attempt_id or state.execution_started:
                return
            await state.recorder.discard(state.baseline)
            state.baseline = None
            state.baseline_attempt_id = None

    async def reconcile_outcome(self, run: ChangeSetRun, attempt_id: str, outcome: str) -> None:
        async with self._lock:
            if await run_sqlite_write(
                self.write_worker, lambda: self.store.reconcile_change_set_outcome(run.id, attempt_id, outcome)
            ):
                return
            state = self._states.get(run.id)
            if state is None or (not state.execution_started and state.baseline is None):
                return
            latest = state.latest
            execution_id = latest.execution_id if latest is not None else "unknown"
            tool_call_id = latest.tool_call_id if latest is not None else "unknown"
            change_set = _incomplete(run.id, attempt_id, execution_id, "baseline_lost")
            await self._persist(
                run,
                change_set,
                attempt_id=attempt_id,
                execution_id=execution_id,
                tool_call_id=tool_call_id,
                attempts=(change_set,),
                prior_attempts=state.prior_attempts,
                history_limitations=state.prior_limitations,
                outcome=outcome,
                home=latest.scope.runtime_home if latest is not None else None,
            )

    async def finalize_run(self, run: ChangeSetRun, attempt_id: str, outcome: str) -> None:
        async with self._lock:
            state = self._states.get(run.id)
            if state is None:
                await self._finalize_lost(run, attempt_id, outcome, None)
                return
            if state.baseline is None:
                if (
                    attempt_id in state.closed_attempts
                    or self.store.change_set_artifact(run.id, attempt_id) is not None
                ):
                    return
                await self._finalize_lost(run, attempt_id, outcome, state.latest)
                return
            if state.baseline_attempt_id != attempt_id:
                raise RuntimeError("change_set_attempt_mismatch")
            baseline = state.baseline
            state.baseline = None
            state.baseline_attempt_id = None
            state.closed_attempts.add(attempt_id)
            finished: ChangeSet | None = None
            try:
                finished = await state.recorder.finish(baseline)
                series = await state.recorder.aggregate(run.id)
                final_set = series.aggregate
                attempts = series.attempts
                if state.prior_evidence:
                    final_set = replace(final_set, complete=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("ChangeSet finish failed", extra={"event": "change_set.finalize_failed"})
                failure_code = getattr(exc, "code", None) or "change_set_finish_failed"
                if finished is not None:
                    limitations = tuple(dict.fromkeys((*finished.limitations, "finalize_failed")))
                    final_set = replace(finished, complete=False, limitations=limitations)
                    attempts = (finished,)
                else:
                    final_set = _incomplete(run.id, attempt_id, state.latest.execution_id, "finalize_failed")
                    attempts = ()
                if state.prior_evidence:
                    final_set = replace(final_set, complete=False)
                await self._persist(
                    run,
                    final_set,
                    attempt_id=attempt_id,
                    execution_id=state.latest.execution_id,
                    tool_call_id=state.latest.tool_call_id,
                    attempts=attempts,
                    prior_attempts=state.prior_attempts,
                    history_limitations=state.prior_limitations,
                    outcome=outcome,
                    home=state.latest.scope.runtime_home,
                    failure_code=failure_code,
                )
                await self._emit_finalize_failed(
                    run.id,
                    attempt_id,
                    state.latest.execution_id,
                    state.latest.tool_call_id,
                    failure_code,
                )
                return
            if finished is not None and not attempts:
                attempts = (finished,)
            await self._persist(
                run,
                final_set,
                attempt_id=attempt_id,
                execution_id=state.latest.execution_id,
                tool_call_id=state.latest.tool_call_id,
                attempts=attempts,
                prior_attempts=state.prior_attempts,
                history_limitations=state.prior_limitations,
                outcome=outcome,
                home=state.latest.scope.runtime_home,
            )

    async def _finalize_lost(
        self, run: ChangeSetRun, attempt_id: str, outcome: str, latest: ExecutionRequest | None
    ) -> None:
        activity = self.store.last_shell_start(run.id, attempt_id)
        if activity is None:
            return
        execution_id = str(activity.get("execution_id") or "unknown")
        tool_call_id = str(activity.get("tool_call_id") or "unknown")
        change_set = _incomplete(run.id, attempt_id, execution_id, "baseline_lost")
        home = latest.scope.runtime_home if latest is not None else None
        await self._persist(
            run,
            change_set,
            attempt_id=attempt_id,
            execution_id=execution_id,
            tool_call_id=tool_call_id,
            attempts=(change_set,),
            outcome=outcome,
            home=home,
        )

    async def _persist(
        self,
        run: ChangeSetRun,
        change_set: ChangeSet,
        *,
        attempt_id: str,
        execution_id: str,
        tool_call_id: str,
        attempts: tuple[ChangeSet, ...],
        outcome: str,
        home: Any,
        prior_attempts: tuple[dict, ...] = (),
        history_limitations: tuple[str, ...] = (),
        failure_code: str | None = None,
    ) -> bool:
        if self.store.change_set_artifact(run.id, attempt_id) is not None:
            return True
        if home is None:
            try:
                home = self.store.change_set_runtime_home(run.id, attempt_id)
            except Exception:
                logger.exception("ChangeSet runtime home missing", extra={"event": "change_set.home_missing"})
                await self._persist_failure(
                    run,
                    attempt_id,
                    execution_id,
                    tool_call_id,
                    outcome,
                    "change_set_runtime_home_missing",
                )
                return False
        artifact_id = hashlib.sha256(f"{run.id}:{attempt_id}".encode()).hexdigest()[:32]
        try:
            size, sha256 = await asyncio.to_thread(
                ChangeSetPatchStore(home / "change_set_patch").write,
                artifact_id,
                change_set.patch,
            )
        except Exception:
            logger.exception("ChangeSet patch write failed", extra={"event": "change_set.patch_write_failed"})
            await self._persist_failure(
                run,
                attempt_id,
                execution_id,
                tool_call_id,
                outcome,
                "change_set_patch_write_failed",
            )
            return False
        metadata = _metadata(
            change_set,
            run.id,
            attempt_id,
            execution_id,
            tool_call_id,
            attempts,
            outcome,
            failure_code,
            prior_attempts,
            history_limitations,
        )
        try:
            await run_sqlite_write(
                self.write_worker,
                lambda: self.store.save_change_set_patch(
                    run,
                    artifact_id=artifact_id,
                    attempt_id=attempt_id,
                    execution_id=execution_id,
                    tool_call_id=tool_call_id,
                    size=size,
                    content_hash=sha256,
                    metadata=metadata,
                ),
            )
        except Exception:
            logger.exception("ChangeSet artifact registration failed", extra={"event": "change_set.artifact_failed"})
            with contextlib.suppress(Exception):
                ChangeSetPatchStore(home / "change_set_patch").delete(artifact_id, size=size, sha256=sha256)
            await self._persist_failure(
                run,
                attempt_id,
                execution_id,
                tool_call_id,
                outcome,
                "change_set_artifact_register_failed",
            )
            return False
        return True

    async def _persist_failure(
        self,
        run: ChangeSetRun,
        attempt_id: str,
        execution_id: str,
        tool_call_id: str,
        outcome: str,
        failure_code: str,
    ) -> None:
        if self.store.change_set_artifact(run.id, attempt_id) is None:
            failure = _incomplete(run.id, attempt_id, execution_id, "finalize_failed")
            artifact_id = hashlib.sha256(f"{run.id}:{attempt_id}".encode()).hexdigest()[:32]
            metadata = _metadata(
                failure,
                run.id,
                attempt_id,
                execution_id,
                tool_call_id,
                (failure,),
                outcome,
                failure_code,
            )
            with contextlib.suppress(Exception):
                await run_sqlite_write(
                    self.write_worker,
                    lambda: self.store.save_change_set_patch(
                        run,
                        artifact_id=artifact_id,
                        attempt_id=attempt_id,
                        execution_id=execution_id,
                        tool_call_id=tool_call_id,
                        size=0,
                        content_hash=_EMPTY_SHA256,
                        metadata=metadata,
                    ),
                )
        await self._emit_finalize_failed(run.id, attempt_id, execution_id, tool_call_id, failure_code)

    async def _emit_finalize_failed(
        self,
        run_id: str,
        attempt_id: str,
        execution_id: str,
        tool_call_id: str,
        error_code: str,
    ) -> None:
        if self.store.change_set_finalize_failed_exists(run_id, attempt_id):
            return
        try:
            await run_sqlite_write(
                self.write_worker,
                lambda: self.store.append_event(
                    run_id,
                    "change_set.finalize_failed",
                    {
                        "status": "failed",
                        "reason": "change_set_finalize_failed",
                        "error_code": error_code,
                        "limitation": "finalize_failed",
                        "execution_id": execution_id,
                        "tool_call_id": tool_call_id,
                    },
                    attempt_id=attempt_id,
                ),
            )
        except Exception:
            logger.exception("ChangeSet finalize failure event failed", extra={"event": "change_set.event_failed"})

    async def close(self) -> None:
        async with self._lock:
            states = list(self._states.values())
            self._states.clear()
            for state in states:
                await _close_quietly(state.recorder)


async def _close_quietly(recorder: ChangeSetRecorder) -> None:
    try:
        await recorder.close()
    except Exception:
        logger.exception("ChangeSet scratch cleanup failed", extra={"event": "change_set.cleanup_failed"})


def _merge_attempt_entries(prior: tuple[dict, ...], current: tuple[ChangeSet, ...]) -> list[dict]:
    entries: dict[str, dict] = {}
    order: list[str] = []
    for item in prior:
        attempt_id = item.get("attempt_id")
        if not isinstance(attempt_id, str):
            continue
        if attempt_id not in entries:
            order.append(attempt_id)
        entries[attempt_id] = item
    for change_set in current:
        attempt_id = change_set.attempt_id
        if attempt_id not in entries:
            order.append(attempt_id)
        entries[attempt_id] = {
            "attempt_id": change_set.attempt_id,
            "change_set_id": change_set.change_set_id,
            "complete": change_set.complete,
            "files": [asdict(file) for file in change_set.files],
        }
    return [entries[attempt_id] for attempt_id in order]


def _metadata(
    change_set: ChangeSet,
    run_id: str,
    attempt_id: str,
    execution_id: str,
    tool_call_id: str,
    attempts: tuple[ChangeSet, ...],
    outcome: str,
    failure_code: str | None = None,
    prior_attempts: tuple[dict, ...] = (),
    history_limitations: tuple[str, ...] = (),
) -> dict:
    payload = {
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
        "history_limitations": list(history_limitations),
        "attempts": _merge_attempt_entries(prior_attempts, attempts),
    }
    if failure_code is not None:
        payload["failure_code"] = failure_code
    return payload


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
        patch_sha256=_EMPTY_SHA256,
    )
