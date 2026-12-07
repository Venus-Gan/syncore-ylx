"""真实模型 + 真实文件工具 HITL smoke；默认不被 pytest 收集。

通过 HTTP/SSE 让真实模型调用 write_file，验证 approve 只写一次、reject
不写，并检查 Run 终态。文件只写入临时 Workspace。

当前诊断结果：真实模型通过审批后，文件落在 workspace 下嵌套的
Agent Home 路径，而不是 workspace/<filename>；本脚本因此返回非零退出码。
这是待修复的工具路径契约问题，不是脚本通过证据。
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


def _provider_payload(provider_id: str, base_url: str, model: str, key: str) -> dict:
    return {
        "id": provider_id,
        "name": provider_id,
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


def _stream_until(client: TestClient, run_id: str, after: int, stop_types: set[str]) -> tuple[list[dict], int]:
    events: list[dict] = []
    last_seq = after
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after={after}") as response:
        assert response.status_code == 200, response.text
        event_type = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                events.append({"type": event_type, "data": event})
                last_seq = max(last_seq, int(event.get("seq") or 0))
                if event_type in stop_types:
                    break
    return events, last_seq


def _prepare(client: TestClient, provider_id: str, env: dict[str, str]) -> str:
    created = client.post(
        "/api/workbench/providers",
        json=_provider_payload(
            provider_id,
            env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/"),
            env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash"),
            env["OPENAI_API_KEY"],
        ),
    )
    assert created.status_code == 201, created.text
    bootstrap = client.get("/api/workbench/bootstrap").json()
    profile = bootstrap["snapshot"]["profile"]
    bound = client.patch(
        f"/api/workbench/profiles/{profile['id']}",
        json={
            "provider_id": provider_id,
            "model": env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash"),
            "prompt": (
                "文件工具路径必须相对于用户 Workspace，使用 approved.txt 这类相对路径；"
                "不要使用绝对路径或 Agent Home 路径。"
            ),
        },
    )
    assert bound.status_code == 200, bound.text
    conversation = client.post("/api/workbench/conversations", json={"title": f"tool-{provider_id}"})
    assert conversation.status_code == 200, conversation.text
    return conversation.json()["id"]


def _run_case(
    client: TestClient,
    workspace: Path,
    conversation_id: str,
    filename: str,
    decision: str,
    operation_id: str,
) -> dict:
    prompt = (
        f"必须调用 write_file 工具创建文件 {filename}，内容为 APPROVED。"
        "不要只描述步骤，也不要直接回答；等工具结果后再回复 DONE。"
    )
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": prompt, "operation_id": operation_id},
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["run"]["id"]
    events, last_seq = _stream_until(client, run_id, 0, TERMINAL | {"approval.required"})
    approval = next((event for event in events if event["type"] == "approval.required"), None)
    if approval is None:
        return {
            "decision": decision,
            "error": "real model did not request approval",
            "events": [event["type"] for event in events],
            "file_exists": (workspace / filename).exists(),
        }
    approved = client.post(
        f"/api/workbench/runs/{run_id}/approval",
        json={"decision": decision},
    )
    if approved.status_code != 200:
        return {"decision": decision, "error": approved.text[:400], "events": [event["type"] for event in events]}
    followup, last_seq = _stream_until(client, run_id, last_seq, TERMINAL)
    run = client.get(f"/api/workbench/runs/{run_id}").json()
    path = workspace / filename
    found = [str(item.relative_to(workspace)) for item in workspace.rglob("*") if item.is_file()]
    return {
        "decision": decision,
        "run_status": run.get("status"),
        "run_error": run.get("error"),
        "file_exists": path.exists(),
        "file_content": path.read_text(encoding="utf-8") if path.exists() else None,
        "workspace_files": found,
        "approval_payload": approval["data"].get("payload"),
        "followup_events": [event["type"] for event in followup],
        "events": [event["type"] for event in events],
    }


def main() -> None:
    env = _read_env(Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env"))))
    if not env.get("OPENAI_API_KEY"):
        raise SystemExit("未配置 OPENAI_API_KEY；请设置 LIVE_ENV_FILE")
    with tempfile.TemporaryDirectory(prefix="syncore-tool-hitl-") as temporary:
        root = Path(temporary)
        workspace = root / "workspace"
        app = create_app(
            Settings(
                data_dir=root / "data",
                workspace_dir=workspace,
                runtime="octop",
                secret_store="file",
                environment="development",
                stream_delay=0,
            )
        )
        with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
            token_response = client.get("/api/workbench/local-token")
            token_response.raise_for_status()
            client.headers[TOKEN_HEADER_NAME] = token_response.json()["token"]
            results = []
            for decision, filename in (("approve", "approved.txt"), ("reject", "rejected.txt")):
                conversation_id = _prepare(client, f"tool-{decision}", env)
                results.append(
                    _run_case(
                        client,
                        workspace,
                        conversation_id,
                        filename,
                        decision,
                        f"live-tool-{decision}-0001",
                    )
                )
            print(json.dumps(results, ensure_ascii=False, indent=2))
            approve_ok = (
                results[0].get("file_exists") is True
                and results[0].get("file_content") == "APPROVED"
                and results[0].get("run_status") == "succeeded"
            )
            reject_ok = results[1].get("file_exists") is False
            if not approve_ok or not reject_ok:
                raise SystemExit(1)


if __name__ == "__main__":
    main()
