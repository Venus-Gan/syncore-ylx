"""S8 复现入口共同检查真实 Run 的冻结授权，不改写运行时请求。"""

from h3_provider import Rejected

from domain.policy import DISABLED_TOOL_NAMES, allowed_tools_for_run
from domain.toolchain import SYSTEM_BIN_DIRS, ToolchainGrant


def require_frozen_shell(context: dict) -> ToolchainGrant:
    grant = context["toolchain"]
    if not isinstance(grant, ToolchainGrant) or grant.manifest_hash != context["snapshot"].toolchain_manifest_hash:
        raise Rejected("toolchain_unavailable")
    grant.verify_integrity()
    if not SYSTEM_BIN_DIRS.isdisjoint(grant.path):
        raise Rejected("toolchain_unavailable")
    if (
        "shell" in allowed_tools_for_run(allow_shell=False)
        or "shell" not in allowed_tools_for_run(allow_shell=True)
        or {"bash", "execute"}.intersection(allowed_tools_for_run(allow_shell=True))
        or not {"bash", "execute"}.issubset(DISABLED_TOOL_NAMES)
    ):
        raise Rejected("production_policy_changed")
    return grant
