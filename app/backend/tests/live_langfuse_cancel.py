"""真实模型取消 + 本地 Langfuse trace smoke；默认不被 pytest 收集。

通过 HTTP/SSE 在首个正文增量后取消 Run，验证本地 cancelled 终态、
Langfuse root trace 和 conversation session。输出不包含正文或任何密钥。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND / "src"))

from live_tool_hitl_smoke import (  # noqa: E402
    TERMINAL,
    _provider_payload,
    _read_env,
    _stream_until,
    _trace_for_session,
)

from config import Settings  # noqa: E402
from local_security import TOKEN_HEADER  # noqa: E402
from main import create_app  # noqa: E402

TOKEN_HEADER_NAME = TOKEN_HEADER.decode("ascii")


def main() -> None:
    provider_env = _read_env(Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env"))))
    langfuse_env = _read_env(Path(os.environ.get("LANGFUSE_ENV_FILE", str(ROOT / "infra/compose/langfuse/.env"))))
    if not provider_env.get("OPENAI_API_KEY"):
        raise SystemExit("未配置 OPENAI_API_KEY；请设置 LIVE_ENV_FILE")
    public_key = langfuse_env.get("LANGFUSE_INIT_PROJECT_PUBLIC_KEY", "")
    secret_key = langfuse_env.get("LANGFUSE_INIT_PROJECT_SECRET_KEY", "")
    if not public_key or not secret_key:
        raise SystemExit("Langfuse 初始化 key 缺失；请设置 LANGFUSE_ENV_FILE")
    host = langfuse_env.get("LANGFUSE_NEXTAUTH_URL", "http://127.0.0.1:3000")
    model = provider_env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash")

    with tempfile.TemporaryDirectory(prefix="syncore-langfuse-cancel-") as temporary:
        root = Path(temporary)
        settings = Settings(
            data_dir=root / "data",
            workspace_dir=root / "workspace",
            runtime="octop",
            secret_store="file",
            environment="development",
            stream_delay=0,
            langfuse_enabled=True,
            langfuse_host=host,
            langfuse_public_key=public_key,
            langfuse_secret_key=secret_key,
        )
        app = create_app(settings)
        with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
            observability_enabled = app.state.observability.enabled
            token_response = client.get("/api/workbench/local-token")
            token_response.raise_for_status()
            client.headers[TOKEN_HEADER_NAME] = token_response.json()["token"]
            created = client.post(
                "/api/workbench/providers",
                json=_provider_payload(
                    "langfuse-cancel-provider",
                    provider_env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/"),
                    model,
                    provider_env["OPENAI_API_KEY"],
                ),
            )
            assert created.status_code == 201, created.text
            bootstrap = client.get("/api/workbench/bootstrap").json()
            workspace_id = bootstrap["current_workspace_id"]
            bound = client.patch(
                f"/api/workbench/workspaces/{workspace_id}/runtime-config",
                json={
                    "provider_id": "langfuse-cancel-provider",
                    "model": model,
                    "prompt": "直接回答用户，不调用任何工具。",
                },
            )
            assert bound.status_code == 200, bound.text
            conversation = client.post("/api/workbench/conversations", json={"title": "langfuse-cancel"})
            assert conversation.status_code == 200, conversation.text
            conversation_id = conversation.json()["id"]
            admitted = client.post(
                f"/api/workbench/conversations/{conversation_id}/runs",
                json={
                    "message": "请连续写一篇至少 5000 字的中文分布式系统技术长文，不使用工具，尽快开始正文。",
                    "operation_id": "langfuse-cancel-operation-0001",
                },
            )
            assert admitted.status_code == 202, admitted.text
            run_id = admitted.json()["run"]["id"]
            initial, last_seq = _stream_until(
                client,
                run_id,
                0,
                {"message.delta", "run.completed", "run.failed", "run.cancelled"},
            )
            assert initial and initial[-1]["type"] == "message.delta", initial[-1]["type"]
            cancelled = client.post(f"/api/workbench/runs/{run_id}/cancel")
            assert cancelled.status_code == 200, cancelled.text
            remaining, _ = _stream_until(client, run_id, last_seq, TERMINAL)
            run = client.get(f"/api/workbench/runs/{run_id}").json()
            assert run.get("status") == "cancelled", run

    trace = _trace_for_session(host, public_key, secret_key, conversation_id)
    result = {
        "model": model,
        "observability_enabled": observability_enabled,
        "run_status": run.get("status"),
        "event_types": dict(sorted(Counter(item["type"] for item in [*initial, *remaining]).items())),
        "trace_found": trace is not None,
        "trace_id": trace.get("traceId") if trace else None,
        "trace_session": trace.get("sessionId") if trace else None,
        "run_id": run_id,
        "conversation_id": conversation_id,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not observability_enabled or not trace or trace.get("sessionId") != conversation_id:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
