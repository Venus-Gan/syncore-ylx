"""迁移兼容入口：Profile 请求级覆盖的唯一实现位于 application/runs/profile.py。"""

from __future__ import annotations

from application.runs.profile import effective_profile

__all__ = ["effective_profile"]
