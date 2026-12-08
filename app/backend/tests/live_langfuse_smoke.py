"""真实模型 + 本地 Langfuse 上报 smoke；默认不被 pytest 收集。

前置：infra/compose/langfuse 已启动，且 provider 配置可从 LIVE_ENV_FILE 读取。
脚本使用临时数据根，开启 Langfuse，执行一次真实 Chat 请求，flush 后轮询
Langfuse API 验证 trace、session 和 Run metadata。不会打印 API key 或正文。
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx

BACKEND = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND / "src"))

from config import Settings  # noqa: E402
from main import create_app  # noqa: E402
from providers import ProviderModel, ProviderRecord  # noqa: E402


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


async def main() -> None:
    provider_env = _read_env(Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env"))))
    langfuse_env = _read_env(Path(os.environ.get("LANGFUSE_ENV_FILE", str(ROOT / "infra/compose/langfuse/.env"))))
    api_key = provider_env.get("OPENAI_API_KEY", "")
    if not api_key:
        raise SystemExit("未配置 OPENAI_API_KEY；请设置 LIVE_ENV_FILE")
    public_key = langfuse_env.get("LANGFUSE_INIT_PROJECT_PUBLIC_KEY", "")
    secret_key = langfuse_env.get("LANGFUSE_INIT_PROJECT_SECRET_KEY", "")
    host = langfuse_env.get("LANGFUSE_NEXTAUTH_URL", "http://127.0.0.1:3000").rstrip("/")
    if not public_key or not secret_key:
        raise SystemExit("Langfuse 初始化 key 缺失；请先启动 infra/compose/langfuse")

    model = provider_env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash")
    base_url = provider_env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    suffix = uuid4().hex
    conversation_id = f"langfuse-live-smoke-{suffix}"
    profile_id = f"profile-langfuse-live-{suffix}"
    run_id = f"run-langfuse-live-{suffix}"

    with tempfile.TemporaryDirectory(prefix="syncore-langfuse-smoke-") as temporary:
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
        counts = {}
        text_length = 0
        async with app.router.lifespan_context(app):
            providers = app.state.providers
            runtime = app.state.coordinator.runtime
            providers.create(
                ProviderRecord(
                    id="langfuse-live-chat",
                    name="Langfuse live chat",
                    protocol="openai-chat",
                    base_url=base_url,
                    models=[
                        ProviderModel(
                            id=model,
                            display_name=model,
                            context_window=131_072,
                            max_output_tokens=512,
                            application_context_window=131_072,
                            application_max_output_tokens=512,
                            input_modalities=["text"],
                            thinking=False,
                        )
                    ],
                ),
                api_key,
            )
            workspace = root / "workspace-live"
            agent_home = root / "agent-home-live"
            workspace.mkdir(parents=True)
            agent_home.mkdir(parents=True)
            profile = SimpleNamespace(
                id=profile_id,
                workspace_id="workspace-langfuse-live",
                kind="default",
                name="Langfuse live",
                model=model,
                provider_id="langfuse-live-chat",
                thinking=False,
                prompt="只回复 OK",
                workspace=str(workspace),
                agent_home=str(agent_home),
            )
            prepared = await runtime.prepare_request(profile)
            request = replace(
                prepared,
                run_context={
                    "operation_id": f"operation-langfuse-live-{suffix}",
                    "run_id": run_id,
                    "conversation_id": conversation_id,
                },
            )
            async for event in runtime.stream(
                request,
                conversation_id,
                run_id,
                "只回复 OK",
                None,
            ):
                event_type = str(event.get("type", "unknown"))
                counts[event_type] = counts.get(event_type, 0) + 1
                if event_type == "text":
                    text_length += len(str(event.get("content", "")))
            observability_enabled = app.state.observability.enabled
            await app.state.observability.flush(run_id)

    auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}"}
    # Langfuse v4 events_only 已移除 legacy /api/public/traces；
    # 使用 v2 observations 读取事件，并在本地脚本中按 root observation 定位本次 trace。
    trace = None
    async with httpx.AsyncClient(timeout=20.0) as client:
        for _ in range(20):
            response = await client.get(
                f"{host}/api/public/v2/observations",
                params={"limit": 100},
                headers=headers,
            )
            response.raise_for_status()
            payload = response.json()
            observations = payload.get("data", [])
            roots = [item for item in observations if item.get("isRootObservation") and item.get("name") == profile_id]
            if roots:
                # 同名 root 可能来自上一次 smoke；取最新一条，避免复用旧 trace。
                trace = max(roots, key=lambda item: str(item.get("startTime") or ""))
                break
            await asyncio.sleep(1.5)

    result = {
        "host": host,
        "model": model,
        "observability_enabled": observability_enabled,
        "events": counts,
        "text_length": text_length,
        "trace_found": trace is not None,
        "trace_id": trace.get("traceId") if trace else None,
        "root_observation_id": trace.get("id") if trace else None,
        "session_id": trace.get("sessionId") if trace else None,
        "metadata": trace.get("metadata") if trace else None,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not observability_enabled or not trace or text_length == 0:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
