"""Run 级调用账本。调用方在同一写事务中读取、核准和替换 JSON。"""

from db_models import RunAttemptRecord, RunRecord, iso_now
from errors import ConflictError, ValidationError

CALLS = {"model": "model_calls", "tool": "tool_calls", "invocation": "invocations"}
TOKENS = ("input_tokens", "output_tokens", "total_tokens")
USAGE_KEYS = (*TOKENS, "uncached_input_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")
LIMITS = {f"max_{key}" for key in (*CALLS.values(), *TOKENS)}


def budget_snapshot(budget: dict | None) -> dict:
    limits = dict(budget or {})
    versions = {key: limits.pop(key, None) for key in ("pricing_version", "repetition_version")}
    if any(value is not None and not isinstance(value, str) for value in versions.values()):
        raise ValidationError("invalid_budget", "预算版本必须是字符串")
    if any(key not in LIMITS or type(value) is not int or value < 0 for key, value in limits.items()):
        raise ValidationError("invalid_budget", "仅支持非负整数的调用次数和 token 限额")
    return {"limits": limits, **versions}


def _add_usage(previous: dict | None, delta: dict, call_id: str | None) -> dict:
    current = dict(previous or {})
    for key, value in delta.items():
        current[key] = current.get(key, 0) + value
    current["calls"] = current.get("calls", 0) + 1
    if call_id:
        current["call_ids"] = [*current.get("call_ids", []), call_id][-128:]
    return current


class RunBudget:
    """跨 Attempt 使用同一预占表，已结算的调用保留身份，避免依赖展示用的最近 128 个 ID。"""

    def __init__(self, run: RunRecord):
        self.run = run
        ledger = (run.usage_ledger or {}).get("_budget", {})
        self.limits = ledger.get("limits", {})
        self.calls = dict(ledger.get("calls", {}))
        self.gaps = set(ledger.get("coverage_gaps", []))
        usage = run.usage or {}
        self.settled = {key: usage.get(key, 0) for key in TOKENS}
        self.settled.update(model_calls=usage.get("calls", 0), tool_calls=0, invocations=0)
        self.settled.update(ledger.get("settled", {}))

    def _save(self) -> None:
        self.run.usage_ledger = {
            **(self.run.usage or {}),
            "_budget": {
                "limits": self.limits,
                "calls": self.calls,
                "settled": self.settled,
                "coverage_gaps": sorted(self.gaps),
            },
        }
        self.run.updated_at = iso_now()

    def summary(self) -> dict:
        reserved = dict.fromkeys(self.settled, 0)
        for call in self.calls.values():
            for key, value in call.get("reserved", {}).items():
                reserved[key] += value
        return {
            "limits": self.limits,
            "settled": self.settled,
            "reserved": reserved,
            "coverage_gaps": sorted(self.gaps),
        }

    def reserve(self, attempt_id: str, call_id: str, kind: str, tokens: dict) -> None:
        if not call_id or kind not in CALLS or any(type(v) is not int or v < 0 for v in tokens.values()):
            raise ValidationError("invalid_budget", "预占必须提供调用标识、有效类型和非负整数用量")
        tokens = {key: tokens.get(key, 0) for key in TOKENS}
        amounts = {CALLS[kind]: 1, **tokens}
        claim = {"attempt_id": attempt_id, "kind": kind, "requested": dict(tokens), "reserved": amounts}
        if call_id in self.calls or call_id in (self.run.usage or {}).get("call_ids", []):
            existing = self.calls.get(call_id)
            if (
                existing is not None
                and existing.get("attempt_id") == attempt_id
                and existing.get("kind") == kind
                and existing.get("requested", existing.get("reserved")) == tokens
            ):
                return
            raise ConflictError("budget_call_conflict", "调用已结算或预占参数不一致")
        reserved = self.summary()["reserved"]
        if kind == "model":
            # 没有可信预估时保守预占该维度的全部剩余额度；实际 usage 到达后
            # 立即释放未使用部分，避免并发请求都以 0 预占穿过 token 硬限。
            for key in TOKENS:
                limit = self.limits.get(f"max_{key}")
                if limit is not None and amounts[key] == 0:
                    available = limit - self.settled[key] - reserved[key]
                    if available <= 0:
                        raise ConflictError("budget_exceeded", "Run 预算不足")
                    amounts[key] = available
            self.gaps.update(("sdk_internal_retry_coverage_unknown", "summary_call_coverage_unknown"))
        amounts["total_tokens"] = max(amounts["total_tokens"], amounts["input_tokens"] + amounts["output_tokens"])
        for key, value in amounts.items():
            limit = self.limits.get(f"max_{key}")
            if limit is not None and self.settled[key] + reserved[key] + value > limit:
                raise ConflictError("budget_exceeded", "Run 预算不足")
        self.calls[call_id] = claim
        self._save()

    def finish_attempt(self, attempt: RunAttemptRecord) -> None:
        """执行已退出但仍缺结果的调用按未知用量结清，不永久占用预算。"""
        pending = [
            call_id
            for call_id, claim in self.calls.items()
            if claim.get("attempt_id") == attempt.id and "reserved" in claim
        ]
        for call_id in pending:
            self.settle(attempt, call_id, None)

    def settle_if_reserved(self, attempt: RunAttemptRecord, call_id: str, usage: dict | None = None) -> None:
        """兼容预算功能接入前已经存在的 Invocation 或副作用记录。"""
        if call_id in self.calls:
            self.settle(attempt, call_id, usage)

    def settle(self, attempt: RunAttemptRecord, call_id: str | None, usage: dict | None, *, observed=False) -> None:
        claim = self.calls.get(call_id)
        if claim is None:
            if not observed:
                raise ConflictError("budget_not_reserved", "调用没有预占记录")
            if call_id and call_id in (self.run.usage or {}).get("call_ids", []):
                return
            # Octop usage call_id 与模型 handler 调用 ID 不保证相同；把本 Attempt
            # 唯一未结算的模型预占归并到 usage ID，避免把一次模型调用计数两次。
            pending = [
                (key, value)
                for key, value in self.calls.items()
                if value.get("attempt_id") == attempt.id and value.get("kind") == "model" and "reserved" in value
            ]
            if len(pending) == 1:
                reserved_id, claim = pending[0]
                self.calls.pop(reserved_id)
                if call_id:
                    self.calls[call_id] = claim
            else:
                claim = {"attempt_id": attempt.id, "kind": "model"}
                self.gaps.add("unreserved_usage")
        elif observed and "reserved" not in claim:
            # 重试可能再次收到已结算的旧 usage，Run 内按调用去重。
            return
        elif claim["attempt_id"] != attempt.id:
            raise ConflictError("execution_identity_stale", "调用不属于指定 Attempt")
        elif "reserved" not in claim:
            return
        kind = claim["kind"]
        if observed and kind != "model":
            raise ConflictError("budget_call_conflict", "模型用量与预占类型不一致")
        if call_id:
            self.calls[call_id] = {"attempt_id": attempt.id, "kind": kind}
        else:
            self.gaps.add("missing_call_id")
        self.settled[CALLS[kind]] += 1
        if kind == "model":
            delta = {k: v for k, v in (usage or {}).items() if k in USAGE_KEYS and type(v) is int and v >= 0}
            if "total_tokens" not in delta and {"input_tokens", "output_tokens"} <= delta.keys():
                delta["total_tokens"] = delta["input_tokens"] + delta["output_tokens"]
            if "total_tokens" not in delta:
                self.gaps.add("missing_usage")
            if delta:
                for key in TOKENS:
                    self.settled[key] += delta.get(key, 0)
                self.run.usage_ledger = _add_usage(self.run.usage_ledger, delta, call_id)
                attempt.usage = _add_usage(attempt.usage, delta, call_id)
        self._save()
