"""Langfuse 不可用与真实失败 Run 的隔离 smoke；默认不被 pytest 收集。

覆盖：
1. Langfuse host 不可达时，真实模型 Run 仍成功，flush 失败不改变本地终态。
2. Langfuse 正常但 Provider 不可达时，Run 失败而不是卡死或影响 Host。

不要求 trace 一定入库；该脚本验证的是本地运行与观测的故障隔离。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from config import Settings  # noqa: E402
from local_security import TOKEN_HEADER  # noqa: E402
from main import create_app  # noqa: E402

TOKEN_HEADER_NAME = TOKEN_HEADER.decode("ascii")
TERMINAL = {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}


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


def _provider_payload(base_url: str, model: str, key: str) -> dict:
    return {
        "id": "resilience-provider",
        "name": "Resilience Provider",
        "protocol": "openai-chat",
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


def _run_case(settings: Settings, provider_base: str, provider_env: dict[str, str]) -> dict:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        token_response = client.get("/api/workbench/local-token")
        token_response.raise_for_status()
        client.headers[TOKEN_HEADER_NAME] = token_response.json()["token"]
        created = client.post(
            "/api/workbench/providers",
            json=_provider_payload(
                provider_base,
                provider_env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash"),
                provider_env["OPENAI_API_KEY"],
            ),
        )
        assert created.status_code == 201, created.text
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        bound = client.patch(
            f"/api/workbench/workspaces/{workspace_id}/runtime-config",
            json={
                "provider_id": "resilience-provider",
                "model": provider_env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash"),
            },
        )
        assert bound.status_code == 200, bound.text
        conversation = client.post("/api/workbench/conversations", json={"title": "resilience"})
        assert conversation.status_code == 200, conversation.text
        conversation_id = conversation.json()["id"]
        admitted = client.post(
            f"/api/workbench/conversations/{conversation_id}/runs",
            json={"message": "只回复 OK", "operation_id": "resilience-op-0001"},
        )
        assert admitted.status_code == 202, admitted.text
        run_id = admitted.json()["run"]["id"]
        event_types = []
        text_length = 0
        with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after=0") as response:
            assert response.status_code == 200, response.text
            event_type = None
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event_type = line[7:]
                elif line.startswith("data: "):
                    event = json.loads(line[6:])
                    event_types.append(event_type)
                    if event_type == "message.delta":
                        text_length += len(str((event.get("payload") or {}).get("text", "")))
                    if event_type in TERMINAL:
                        break
        run = client.get(f"/api/workbench/runs/{run_id}").json()
        return {
            "status": run.get("status"),
            "error": run.get("error"),
            "text_length": text_length,
            "event_types": event_types,
            "observability_enabled": app.state.observability.enabled,
        }


def main() -> None:
    provider_env = _read_env(Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env"))))
    if not provider_env.get("OPENAI_API_KEY"):
        raise SystemExit("未配置 OPENAI_API_KEY；请设置 LIVE_ENV_FILE")
    langfuse_env = _read_env(Path(os.environ.get("LANGFUSE_ENV_FILE", "")))
    public_key = langfuse_env.get("LANGFUSE_INIT_PROJECT_PUBLIC_KEY", "")
    secret_key = langfuse_env.get("LANGFUSE_INIT_PROJECT_SECRET_KEY", "")
    if not public_key or not secret_key:
        raise SystemExit("未配置 Langfuse key；请设置 LANGFUSE_ENV_FILE")
    model = provider_env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash")
    base = provider_env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")

    with tempfile.TemporaryDirectory(prefix="syncore-langfuse-resilience-") as temporary:
        root = Path(temporary)

        def settings_for(name: str, host: str) -> Settings:
            case_root = root / name
            return Settings(
                data_dir=case_root / "data",
                workspace_dir=case_root / "workspace",
                runtime="octop",
                secret_store="file",
                environment="development",
                stream_delay=0,
                langfuse_enabled=True,
                langfuse_host=host,
                langfuse_public_key=public_key,
                langfuse_secret_key=secret_key,
            )

        outage = _run_case(settings_for("outage", "http://127.0.0.1:1"), base, provider_env)
        failure = _run_case(
            settings_for("failure", langfuse_env.get("LANGFUSE_NEXTAUTH_URL", "http://127.0.0.1:3000")),
            "http://127.0.0.1:1/v1",
            provider_env,
        )

    result = {"outage": outage, "failure": failure, "model": model}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if outage.get("status") != "succeeded" or outage.get("text_length", 0) == 0:
        raise SystemExit(1)
    if failure.get("status") != "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
