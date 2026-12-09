"""迁移兼容入口：runtime port 由 application/runs 拥有。"""

from __future__ import annotations

from application.runs.ports import RuntimeAdapter

__all__ = ["RuntimeAdapter"]
