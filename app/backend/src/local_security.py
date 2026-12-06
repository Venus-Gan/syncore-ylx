from __future__ import annotations

import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import stat
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

TOKEN_HEADER = b"x-syncore-token"
TOKEN_FILENAME = "local-api-token"
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")
_HEALTH_PATH = "/api/health"
_TOKEN_PATH = "/api/workbench/local-token"


class LocalApiTokenError(RuntimeError):
    """本地 API token 文件不可安全使用。消息不得包含 token 内容。"""


@dataclass(frozen=True)
class LocalSecurityState:
    token: str
    allowed_origins: frozenset[str]
    max_request_body_bytes: int
    rate_limit_requests: int
    rate_limit_window_seconds: float


def token_file_path(data_dir: Path) -> Path:
    return data_dir / TOKEN_FILENAME


def _read_token(path: Path) -> str:
    try:
        mode = os.lstat(path).st_mode
    except OSError as exc:
        raise LocalApiTokenError(f"本地 API token 文件不可用：{path}") from exc
    if stat.S_ISLNK(mode):
        raise LocalApiTokenError(f"本地 API token 文件不能是符号链接：{path}")
    if not stat.S_ISREG(mode):
        raise LocalApiTokenError(f"本地 API token 路径不是普通文件：{path}")
    if os.name == "posix" and stat.S_IMODE(mode) != 0o600:
        raise LocalApiTokenError(f"本地 API token 文件权限必须为 0600：{path}")
    try:
        with path.open("r", encoding="ascii", newline="") as handle:
            raw = handle.read(128)
    except (OSError, UnicodeError) as exc:
        raise LocalApiTokenError(f"本地 API token 文件无法读取：{path}") from exc
    token = raw.strip()
    if not _TOKEN_PATTERN.fullmatch(token):
        raise LocalApiTokenError(f"本地 API token 文件内容损坏：{path}")
    return token


def load_or_create_local_token(data_dir: Path) -> str:
    """在数据根原子创建或复用随机 token；任何不安全状态都明确失败。"""
    path = token_file_path(data_dir)
    if os.path.lexists(path):
        return _read_token(path)
    token = secrets.token_urlsafe(32)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        return _read_token(path)
    except OSError as exc:
        raise LocalApiTokenError(f"本地 API token 文件无法创建：{path}") from exc
    try:
        with os.fdopen(descriptor, "w", encoding="ascii", newline="\n") as handle:
            handle.write(token + "\n")
        if os.name == "posix":
            os.chmod(path, 0o600)
    except OSError as exc:
        raise LocalApiTokenError(f"本地 API token 文件无法安全写入：{path}") from exc
    return _read_token(path)


def normalize_origin(value: str) -> str:
    from urllib.parse import urlsplit, urlunsplit

    candidate = value.strip().rstrip("/")
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"web_origin 必须是 http(s) Origin：{value}")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError(f"web_origin 只能包含 scheme、host 与 port：{value}")
    host = parsed.hostname.lower()
    port = f":{parsed.port}" if parsed.port is not None else ""
    bracketed = f"[{host}]" if ":" in host else host
    return urlunsplit((parsed.scheme.lower(), bracketed + port, "", "", ""))


def allowed_local_origins(web_origin: str) -> frozenset[str]:
    normalized = normalize_origin(web_origin)
    values = {normalized}
    from urllib.parse import urlsplit, urlunsplit

    parsed = urlsplit(normalized)
    if parsed.hostname in {"127.0.0.1", "localhost"}:
        counterpart = "localhost" if parsed.hostname == "127.0.0.1" else "127.0.0.1"
        port = f":{parsed.port}" if parsed.port is not None else ""
        values.add(urlunsplit((parsed.scheme, counterpart + port, "", "", "")))
    return frozenset(values)


def is_loopback_host(host: str) -> bool:
    candidate = host.strip().strip("[]").lower()
    if candidate == "localhost":
        return True
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def _split_host_header(value: str) -> tuple[str, str] | None:
    candidate = value.strip()
    if not candidate:
        return None
    if candidate.startswith("["):
        closing = candidate.find("]")
        if closing < 0:
            return None
        hostname = candidate[1:closing]
        remainder = candidate[closing + 1 :]
        if remainder and not remainder.startswith(":"):
            return None
        port = remainder[1:] if remainder else ""
    else:
        if candidate.count(":") > 1:
            return None
        hostname, separator, port = candidate.partition(":")
        if not separator:
            port = ""
    if port and (not port.isdigit() or int(port) > 65535):
        return None
    return hostname, port


def is_allowed_request_host(value: str | None) -> bool:
    if not value:
        return False
    parsed = _split_host_header(value)
    if parsed is None:
        return False
    hostname, _port = parsed
    if hostname.endswith("."):
        return False
    return is_loopback_host(hostname)


class SlidingWindowRateLimiter:
    def __init__(self, requests: int, window_seconds: float) -> None:
        self.requests = requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}

    def hit(self, key: str, now: float | None = None) -> float | None:
        """返回 None 表示放行，否则返回建议的 Retry-After 秒数。"""
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds
        bucket = self._buckets.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.requests:
            return max(0.001, bucket[0] + self.window_seconds - current)
        bucket.append(current)
        if len(self._buckets) > 4096:
            self._prune(cutoff)
        return None

    def _prune(self, cutoff: float) -> None:
        expired = [key for key, bucket in self._buckets.items() if not bucket or bucket[-1] <= cutoff]
        for key in expired:
            self._buckets.pop(key, None)


def _header(scope: dict, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return value.decode("latin-1")
    return None


def _error_body(code: str, message: str) -> bytes:
    return json.dumps(
        {"error": {"code": code, "message": message, "details": {}}},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


async def _send_error(
    send,
    status_code: int,
    code: str,
    message: str,
    headers: list[tuple[bytes, bytes]] | None = None,
):
    body = _error_body(code, message)
    response_headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if headers:
        response_headers.extend(headers)
    await send({"type": "http.response.start", "status": status_code, "headers": response_headers})
    await send({"type": "http.response.body", "body": body})


def _is_allowed_origin(value: str, allowed_origins: frozenset[str]) -> bool:
    try:
        return normalize_origin(value) in allowed_origins
    except ValueError:
        return False


def _valid_token(state: LocalSecurityState, candidate: str | None) -> bool:
    expected = state.token.encode("ascii")
    if candidate is None:
        return False
    try:
        supplied = candidate.encode("latin-1")
    except UnicodeError:
        return False
    return hmac.compare_digest(expected, supplied)


async def _read_limited_body(receive, limit: int):
    chunks: list[bytes] = []
    total = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body = message.get("body", b"")
        total += len(body)
        if total > limit:
            return False
        chunks.append(body)
        if not message.get("more_body", False):
            return b"".join(chunks)


class LocalApiSecurityMiddleware:
    """在 CORS 与业务路由之前执行本机访问控制。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api"):
            await self.app(scope, receive, send)
            return

        app = scope.get("app")
        state: LocalSecurityState | None = getattr(getattr(app, "state", None), "local_security", None)
        limiter: SlidingWindowRateLimiter | None = getattr(getattr(app, "state", None), "rate_limiter", None)
        if state is None or limiter is None:
            await _send_error(send, 503, "local_api_unavailable", "本地 API 安全配置尚未就绪")
            return

        client = scope.get("client")
        peer = client[0] if client else ""
        if not is_loopback_host(peer):
            await _send_error(send, 403, "loopback_required", "只能从本机访问本地 API")
            return
        if not is_allowed_request_host(_header(scope, b"host")):
            await _send_error(send, 403, "host_forbidden", "请求 Host 不属于本机回环地址")
            return

        origin = _header(scope, b"origin")
        if origin is not None and not _is_allowed_origin(origin, state.allowed_origins):
            await _send_error(send, 403, "origin_forbidden", "请求 Origin 不在本地允许列表")
            return

        cors_headers: list[tuple[bytes, bytes]] = []
        if origin is not None:
            cors_headers = [
                (b"access-control-allow-origin", origin.encode("latin-1")),
                (b"vary", b"Origin"),
            ]

        async def reject(status_code: int, code: str, message: str, extra_headers=None):
            headers = list(cors_headers)
            if extra_headers:
                headers.extend(extra_headers)
            await _send_error(send, status_code, code, message, headers)

        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")
        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        if path != _HEALTH_PATH:
            retry_after = limiter.hit(peer)
            if retry_after is not None:
                await reject(
                    429,
                    "rate_limited",
                    "本地 API 请求过于频繁",
                    [(b"retry-after", str(math.ceil(retry_after)).encode("ascii"))],
                )
                return

        if path not in {_HEALTH_PATH, _TOKEN_PATH} and not _valid_token(state, _header(scope, TOKEN_HEADER)):
            await reject(401, "local_token_invalid", "本地访问令牌缺失或无效")
            return

        if method not in {"GET", "HEAD", "OPTIONS"}:
            content_length = _header(scope, b"content-length")
            if content_length:
                try:
                    declared = int(content_length)
                except ValueError:
                    await reject(400, "invalid_content_length", "Content-Length 无效")
                    return
                if declared < 0:
                    await reject(400, "invalid_content_length", "Content-Length 无效")
                    return
                if declared > state.max_request_body_bytes:
                    await reject(413, "request_too_large", "请求体超过本地 API 限制")
                    return
            body = await _read_limited_body(receive, state.max_request_body_bytes)
            if body is None:
                await reject(400, "incomplete_request", "请求体未完整接收")
                return
            if body is False:
                await reject(413, "request_too_large", "请求体超过本地 API 限制")
                return
            delivered = False

            async def replay_body():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            await self.app(scope, replay_body, send)
            return

        await self.app(scope, receive, send)
