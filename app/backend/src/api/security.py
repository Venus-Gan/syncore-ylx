from __future__ import annotations

from fastapi import Request

from errors import WorkbenchError

LOCAL_CLIENTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def require_local_request(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in LOCAL_CLIENTS:
        raise WorkbenchError("local_action_forbidden", "只能从本机执行本地操作", 403)
