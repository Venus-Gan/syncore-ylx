"""Octop SecurityPolicy adapter：把领域安全底线转换为 octop 类型。

策略内容与公共快照事实源在 domain.policy；本模块只负责适配第三方运行时。
"""

from __future__ import annotations

from octop_harness.security.models import (
    FilesystemPolicy,
    FilesystemRule,
    HitlPolicy,
    PiiPolicy,
    SecurityPolicy,
    SkillScanPolicy,
    ToolGuardPolicy,
)

from domain.policy import host_security_policy


def security_policy() -> SecurityPolicy:
    """按领域安全底线构造 Octop 策略；仅本 adapter 导入 octop 类型。"""
    spec = host_security_policy()
    return SecurityPolicy(
        hitl=HitlPolicy(
            enabled=True,
            tools=list(spec.hitl_tools),
            allowed_decisions=list(spec.allowed_decisions),
        ),
        filesystem=FilesystemPolicy(
            enabled=True,
            rules=[
                FilesystemRule(
                    operations=["read", "write"],
                    paths=list(spec.filesystem_deny_paths),
                    mode="deny",
                )
            ],
        ),
        pii=PiiPolicy(enabled=spec.pii_enabled, strategy=spec.pii_strategy),
        skill_scan=SkillScanPolicy(mode=spec.skill_scan_mode),
        tool_guard=ToolGuardPolicy(enabled=spec.tool_guard_enabled, mode=spec.tool_guard_mode),
    )
