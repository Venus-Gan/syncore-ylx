"""通过真实 HTTP/SSE 执行三协议矩阵；默认不被 pytest 收集。

该脚本覆盖 Provider API、Profile 绑定、Conversation/Run API、SSE、RunCoordinator
和 SQLite 读模型；仍使用本机 ASGI TestClient，不启动独立浏览器。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from config import Settings  # noqa: E402
from local_security import TOKEN_HEADER  # noqa: E402
from main import create_app  # noqa: E402

TOKEN_HEADER_NAME = TOKEN_HEADER.decode("ascii")


def _read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _provider_payload(protocol: str, provider_id: str, base_url: str, model: str, key: str) -> dict:
    return {
        "id": provider_id,
        "name": provider_id,
        "protocol": protocol,
        "base_url": base_url,
        "credential": key,
        "models": [
            {
                "id": model,
                "display_name": model,
                "context_window": 131_072,
                "max_output_tokens": 512,
                "application_context_window": 131_072,
                "application_max_output_tokens": 512,
                "input_modalities": ["text"],
                "thinking": False,
            }
        ],
    }


def _read_sse(client: TestClient, run_id: str) -> tuple[list[dict], int]:
    events: list[dict] = []
    text_length = 0
    terminal = {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after=0") as response:
        assert response.status_code == 200, response.text
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                events.append({"type": event_type, "data": event})
                if event_type == "message.delta":
                    text_length += len(str((event.get("payload") or {}).get("text", "")))
                if event_type in terminal:
                    break
    return events, text_length


def main() -> None:
    env = _read_env(Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env"))))
    key = env.get("OPENAI_API_KEY", "")
    if not key:
        raise SystemExit("未配置 OPENAI_API_KEY；请设置 LIVE_ENV_FILE")
    model = env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash")
    base_openai = env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    base_anthropic = (env.get("ANTHROPIC_BASE_URL") or base_openai.removesuffix("/v1")).rstrip("/")
    anthropic_key = env.get("ANTHROPIC_API_KEY") or key
    cases = [
        ("openai-chat", "live-http-chat", base_openai, key),
        ("openai-responses", "live-http-responses", base_openai, key),
        ("anthropic-messages", "live-http-anthropic", base_anthropic, anthropic_key),
    ]

    import tempfile

    with tempfile.TemporaryDirectory(prefix="syncore-http-matrix-") as temporary:
        root = Path(temporary)
        app = create_app(
            Settings(
                data_dir=root / "data",
                workspace_dir=root / "workspace",
                runtime="octop",
                secret_store="file",
                environment="development",
                stream_delay=0,
            )
        )
        results = []
        failures = []
        with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
            token_response = client.get("/api/workbench/local-token")
            token_response.raise_for_status()
            client.headers[TOKEN_HEADER_NAME] = token_response.json()["token"]
            bootstrap = client.get("/api/workbench/bootstrap")
            bootstrap.raise_for_status()
            workspace_id = bootstrap.json()["current_workspace_id"]

            for protocol, provider_id, base_url, credential in cases:
                created = client.post(
                    "/api/workbench/providers",
                    json=_provider_payload(protocol, provider_id, base_url, model, credential),
                )
                if created.status_code != 201:
                    failures.append({"protocol": protocol, "error": created.text[:400]})
                    results.append({"protocol": protocol, "provider_status": created.status_code})
                    continue
                bound = client.patch(
                    f"/api/workbench/workspaces/{workspace_id}/runtime-config",
                    json={"provider_id": provider_id, "model": model},
                )
                conversation = client.post(
                    "/api/workbench/conversations",
                    json={"title": f"live {protocol}"},
                )
                if bound.status_code != 200 or conversation.status_code != 200:
                    failures.append(
                        {
                            "protocol": protocol,
                            "error": f"runtime_config={bound.status_code} conversation={conversation.status_code}",
                        }
                    )
                    continue
                conversation_id = conversation.json()["id"]
                operation_id = f"live-http-{protocol}-0001"
                run_response = client.post(
                    f"/api/workbench/conversations/{conversation_id}/runs",
                    json={"message": "只回复 OK", "operation_id": operation_id},
                )
                if run_response.status_code != 202:
                    failures.append({"protocol": protocol, "error": run_response.text[:400]})
                    continue
                run_id = run_response.json()["run"]["id"]
                events, text_length = _read_sse(client, run_id)
                run = client.get(f"/api/workbench/runs/{run_id}").json()
                usage = run.get("usage")
                result = {
                    "protocol": protocol,
                    "run_status": run.get("status"),
                    "event_types": dict(__import__("collections").Counter(event["type"] for event in events)),
                    "text_length": text_length,
                    "usage": usage,
                }
                results.append(result)
                if run.get("status") != "succeeded" or text_length == 0 or not usage:
                    failures.append(result)

        print(json.dumps(results, ensure_ascii=False, indent=2))
        if failures:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
