"""把 Octop 的 HITL 恢复会话配置绑定到当前 Attempt。

octop-harness 1.0.14 在 hitl_required 到达时缓存该轮 runnable config，
Agent.resume_hitl 在没有显式 config 时只读取这份缓存（缺失时退化为仅含 thread_id
的裸配置）。Host 的显式 Resume 以新 Attempt 构造配置直接驱动协议层；如果不回写
缓存，Run 再次暂停后走无断点恢复（普通 HITL 审批）就会用上一 Attempt 的
host_shell/host_ask_expert 身份，跨 Attempt 复用工具授权上下文。

这里只做一次受控回写与一次显式清除，运行时缺少该缓存入口时失败关闭，不静默回退
到直调协议，否则缺陷会以“看起来能恢复”的形式重新出现。
"""

from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any

logger = logging.getLogger("syncore.workbench.runtime")

_CACHE_ATTRIBUTE = "_hitl_resume_configs"
_ATTEMPT_SCOPED_KEYS = ("host_shell", "host_ask_expert")


def pin_resume_config(agent: Any, thread_id: str, config: dict[str, Any]) -> None:
    """把本轮 Attempt 的确切配置写入运行时恢复缓存。"""
    cache = getattr(agent, _CACHE_ATTRIBUTE, None)
    if not isinstance(cache, dict):
        raise RuntimeError("Runtime 缺少 HITL 恢复配置缓存，拒绝以旧配置恢复")
    cache[thread_id] = deepcopy(config)


def clear_resume_config(agent: Any, thread_id: str) -> None:
    cache = getattr(agent, _CACHE_ATTRIBUTE, None)
    if isinstance(cache, dict):
        cache.pop(thread_id, None)


def drop_stale_resume_config(agent: Any, thread_id: str, attempt_id: str | None) -> bool:
    """无断点恢复前丢弃不属于当前 Attempt 的缓存，返回是否丢弃。

    运行时可能保留了上一 Attempt 的 host_shell/host_ask_expert 身份。缺少当前
    Attempt 身份时不能证明缓存仍然适用，只能清除；随后 Shell 在裸配置下失败关闭，
    不会拿到旧授权的 Run/Attempt。
    """
    cache = getattr(agent, _CACHE_ATTRIBUTE, None)
    if not isinstance(cache, dict):
        return False
    cached = cache.get(thread_id)
    if not isinstance(cached, dict):
        return False
    configurable = cached.get("configurable")
    if not isinstance(configurable, dict):
        cache.pop(thread_id, None)
        return True
    stale = False
    for key in _ATTEMPT_SCOPED_KEYS:
        scoped = configurable.get(key)
        if isinstance(scoped, dict) and scoped.get("attempt_id") not in (None, "", attempt_id):
            stale = True
    if not stale:
        # 同一 Attempt 的普通 HITL 也不能沿用上一次显式 Resume 的命名断点，
        # 否则图会从旧文件审批重新执行，而不是继续当前工具中断。
        changed = False
        for key in ("checkpoint_id", "checkpoint_ns"):
            if key in configurable:
                configurable.pop(key, None)
                changed = True
        if changed:
            cache[thread_id] = deepcopy(cached)
        return changed
    cache.pop(thread_id, None)
    logger.warning(
        "stale hitl resume config dropped",
        extra={
            "event": "runtime.hitl_resume_config_stale",
            "context": {"conversation_id": thread_id, "attempt_id": attempt_id},
        },
    )
    return True
