"""H3-S8 测试专用 Chat Completions 探针。只接收有限的结构化数据。"""

import http.client
import json
import os
import ssl
from functools import partial
from urllib.parse import urlsplit

MODEL = "deepseek-v4.1-flash-1214"
PROTOCOL = "openai.chat.completions.tools"
OPERATORS = {"add": "+", "subtract": "-", "multiply": "*", "floor_divide": "//"}
TOOL = {
    "type": "function",
    "function": {
        "name": "edit_and_test",
        "description": "Choose the arithmetic operator and integer offset in the given template.",
        "parameters": {
            "type": "object",
            "properties": {
                "operator": {"type": "string", "enum": list(OPERATORS)},
                "offset": {"type": "integer", "minimum": -10, "maximum": 10},
            },
            "required": ["operator", "offset"],
            "additionalProperties": False,
        },
    },
}


class Rejected(Exception):
    """只允许固定错误分类进入报告。"""


def from_environment():
    # 在启动任何 Git 或沙箱子进程前移除凭据。
    url = os.environ.pop("REAL_API_BASE_URL", "")
    key = os.environ.pop("REAL_API_KEY", "")
    return partial(_request, url, key)


def _request(url, key, endpoint, body):
    try:
        base = urlsplit(url)
        if base.scheme != "https" or not base.hostname or base.username or base.query or base.fragment or not key:
            raise Rejected("invalid_config")
        client = http.client.HTTPSConnection(base.hostname, base.port, timeout=45, context=ssl.create_default_context())
    except (KeyError, ValueError):
        raise Rejected("invalid_config") from None
    try:
        prefix = base.path.rstrip("/") or "/v1"
        client.request(
            "POST" if body else "GET",
            f"{prefix}/{endpoint}",
            body=json.dumps(body).encode() if body else None,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        response = client.getresponse()
        if response.status != 200:
            return response.status, None
        raw = response.read(1_048_577)
        try:
            return response.status, json.loads(raw) if len(raw) <= 1_048_576 else None
        except (ValueError, RecursionError):
            return response.status, None
    except (OSError, ValueError, http.client.HTTPException):
        raise Rejected("transport_error") from None
    finally:
        client.close()


def _call(request, http, endpoint, body=None):
    status, data = request(endpoint, body)
    http[endpoint] = status
    if status != 200:
        raise Rejected("http_error")
    if not isinstance(data, dict):
        raise Rejected("invalid_response")
    return data


def choose(prompt, http, request):
    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt + " Call edit_and_test exactly once."}],
        "tools": [TOOL],
        "stream": False,
        "max_tokens": 1024,
    }
    data = _call(request, http, "chat/completions", body)
    try:
        (choice,) = data["choices"]
        (call,) = choice["message"]["tool_calls"]
        function = call["function"]
        if (
            call["type"] != "function"
            or function["name"] != "edit_and_test"
            or not isinstance(call["id"], str)
            or not call["id"]
        ):
            raise Rejected("invalid_tool_call")
        args = json.loads(function["arguments"])
        if not isinstance(args, dict) or args.keys() != {"operator", "offset"}:
            raise Rejected("invalid_arguments")
        op, offset = args["operator"], args["offset"]
        if op not in OPERATORS or type(offset) is not int or not -10 <= offset <= 10:
            raise Rejected("invalid_arguments")
        return op, offset
    except (KeyError, TypeError, ValueError, RecursionError):
        raise Rejected("invalid_tool_call") from None


def preflight(request):
    http = {}
    result = {"model": MODEL, "protocol": PROTOCOL, "http": http, "error": None}
    try:
        models = _call(request, http, "models").get("data")
        if not isinstance(models, list) or not any(isinstance(m, dict) and m.get("id") == MODEL for m in models):
            raise Rejected("model_unavailable")
        if choose("Probe only. Set operator=add and offset=2.", http, request) != ("add", 2):
            raise Rejected("unexpected_arguments")
    except Rejected as exc:
        result["error"] = str(exc)
    return result


if __name__ == "__main__":
    evidence = preflight(from_environment())
    print(json.dumps(evidence))
    raise SystemExit(int(bool(evidence["error"])))
