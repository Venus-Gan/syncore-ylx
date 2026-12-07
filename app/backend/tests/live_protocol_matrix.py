"""使用本地 .env 执行 Provider/Runtime 层三协议真实矩阵；默认不被 pytest 收集。

当前网关使用同一 API Key 提供 OpenAI Chat、OpenAI Responses 和 Anthropic
Messages。脚本在临时数据根中创建三个 Provider，不写入开发者工作区、数据库或
系统钥匙串；任何协议没有正文、usage 或抛出异常都会以非零退出码结束。
本脚本直接调用 Runtime，不覆盖 HTTP/SSE、RunCoordinator 和前端链路。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from config import Settings  # noqa: E402
from main import create_app  # noqa: E402
from providers import ProviderModel, ProviderRecord  # noqa: E402


def _read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _session(protocol: str, provider_id: str, base_url: str, model: str, api_key: str):
    return {
        "protocol": protocol,
        "provider_id": provider_id,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
    }


async def main() -> None:
    env_file = Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env")))
    env = _read_env(env_file) if env_file.exists() else {}  # noqa: ASYNC240 - 启动前一次性读取本地配置
    for name in (
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_MODEL_NAME",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_API_KEY",
    ):
        env.setdefault(name, os.environ.get(name, ""))
    model = env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash")
    openai_key = env.get("OPENAI_API_KEY", "")
    if not openai_key:
        raise SystemExit("未配置 OPENAI_API_KEY；请在 app/backend/.env 本机文件中设置")
    base_openai = env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    # Anthropic 的 base URL 不含 /v1；当前网关与 OpenAI 端点同主机。
    base_anthropic = (env.get("ANTHROPIC_BASE_URL") or base_openai.removesuffix("/v1")).rstrip("/")
    anthropic_key = env.get("ANTHROPIC_API_KEY") or openai_key
    cases = [
        _session("openai-chat", "live-chat", base_openai, model, openai_key),
        _session("openai-responses", "live-responses", base_openai, model, openai_key),
        _session("anthropic-messages", "live-anthropic", base_anthropic, model, anthropic_key),
    ]

    with tempfile.TemporaryDirectory(prefix="syncore-protocol-matrix-") as temporary:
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
        results = []
        failures = []
        async with app.router.lifespan_context(app):
            providers = app.state.providers
            runtime = app.state.coordinator.runtime
            for case in cases:
                protocol = case["protocol"]
                provider_id = case["provider_id"]
                providers.create(
                    ProviderRecord(
                        id=provider_id,
                        name=provider_id,
                        protocol=protocol,
                        base_url=case["base_url"],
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
                    case["api_key"],
                )
                workspace = root / "workspaces" / protocol
                agent_home = root / "agents" / protocol
                workspace.mkdir(parents=True)
                agent_home.mkdir(parents=True)
                profile = SimpleNamespace(
                    id=f"profile-{protocol}",
                    workspace_id=f"workspace-{protocol}",
                    kind="default",
                    name=f"Live {protocol}",
                    model=model,
                    provider_id=provider_id,
                    thinking=False,
                    prompt="只回复 OK",
                    workspace=str(workspace),
                    agent_home=str(agent_home),
                )
                counts: Counter[str] = Counter()
                text_length = 0
                error: str | None = None
                try:
                    async for event in runtime.stream(
                        profile,
                        f"conversation-{protocol}",
                        f"run-{protocol}",
                        "只回复 OK",
                        None,
                    ):
                        event_type = str(event.get("type", "unknown"))
                        counts[event_type] += 1
                        if event_type == "text":
                            text_length += len(str(event.get("content", "")))
                except Exception as exc:  # noqa: BLE001 - 真实矩阵需要汇总每个协议的错误
                    error = f"{type(exc).__name__}: {str(exc)[:300]}"
                result = {
                    "protocol": protocol,
                    "events": dict(sorted(counts.items())),
                    "text_length": text_length,
                    "error": error,
                }
                results.append(result)
                if error or text_length == 0 or counts.get("usage", 0) == 0:
                    failures.append(result)

    print(json.dumps(results, ensure_ascii=False, indent=2))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
