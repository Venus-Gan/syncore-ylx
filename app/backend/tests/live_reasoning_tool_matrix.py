"""high 档下三协议真实 write_file/HITL 矩阵；默认不被 pytest 收集。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from live_tool_hitl_smoke import _provider_payload, _read_env, _run_case  # noqa: E402

from config import Settings  # noqa: E402
from local_security import TOKEN_HEADER  # noqa: E402
from main import create_app  # noqa: E402

PROTOCOLS = ("openai-chat", "openai-responses", "anthropic-messages")
TOKEN_HEADER_NAME = TOKEN_HEADER.decode("ascii")


def main() -> None:
    env = _read_env(Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env"))))
    if not env.get("OPENAI_API_KEY"):
        raise SystemExit("未配置 OPENAI_API_KEY；请设置 LIVE_ENV_FILE")
    model = env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash")
    base = env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    results = []
    for protocol in PROTOCOLS:
        with tempfile.TemporaryDirectory(prefix=f"syncore-reasoning-tool-{protocol}-") as temporary:
            root = Path(temporary)
            settings = Settings(
                data_dir=root / "data",
                workspace_dir=root / "workspace",
                runtime="octop",
                secret_store="file",
                environment="development",
                stream_delay=0,
            )
            app = create_app(settings)
            with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
                token = client.get("/api/workbench/local-token")
                token.raise_for_status()
                client.headers[TOKEN_HEADER_NAME] = token.json()["token"]
                provider_id = f"reasoning-tool-{protocol}"
                payload = _provider_payload(provider_id, base, model, env["OPENAI_API_KEY"])
                payload["models"][0]["reasoning_levels"] = ["low", "high"]
                payload["models"][0]["default_reasoning_level"] = "high"
                created = client.post("/api/workbench/providers", json=payload)
                assert created.status_code == 201, created.text
                bootstrap = client.get("/api/workbench/bootstrap").json()
                workspace_id = bootstrap["current_workspace_id"]
                bound = client.patch(
                    f"/api/workbench/workspaces/{workspace_id}/runtime-config",
                    json={
                        "provider_id": provider_id,
                        "model": model,
                        "reasoning_level": "high",
                        "prompt": (
                            "文件工具路径必须相对于用户 Workspace，使用 approved.txt 这类相对路径；不要使用绝对路径。"
                        ),
                    },
                )
                assert bound.status_code == 200, bound.text
                conversation = client.post("/api/workbench/conversations", json={"title": f"reasoning-tool-{protocol}"})
                assert conversation.status_code == 200, conversation.text
                result = _run_case(
                    client,
                    root / "workspace",
                    conversation.json()["id"],
                    "approved.txt",
                    "approve",
                    f"reasoning-tool-{protocol}-0001",
                )
                result.update({"protocol": protocol})
                results.append(result)
                print(json.dumps(result, ensure_ascii=False))
    failures = [
        item for item in results if item.get("run_status") != "succeeded" or item.get("file_content") != "APPROVED"
    ]
    print(json.dumps({"cases": len(results), "failures": len(failures)}, ensure_ascii=False))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
