from __future__ import annotations

from fastapi import Request

from composition.services import ApplicationServices


def services(request: Request) -> ApplicationServices:
    """路由只取得应用用例集合；具体 Store/Runtime adapter 不进入传输层。"""
    return request.app.state.services
