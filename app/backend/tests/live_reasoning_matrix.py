"""真实网关 Reasoning 档位矩阵；默认不被 pytest 收集。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from config import Settings  # noqa: E402
from coordinator import safe_error  # noqa: E402
from main import create_app  # noqa: E402
from providers import ProviderModel, ProviderRecord  # noqa: E402

LEVELS = ("off", "low", "high")
PROTOCOLS = ("openai-chat", "openai-responses", "anthropic-messages")


def read_env(path: Path) -> dict[str, str]:
    values = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value.strip().strip('"').strip("'")
    return values


async def main() -> None:
    env = read_env(Path(os.environ.get("LIVE_ENV_FILE", str(BACKEND / ".env"))))
    if not env.get("OPENAI_API_KEY"):
        raise SystemExit("未配置 OPENAI_API_KEY；请设置 LIVE_ENV_FILE")
    model = env.get("OPENAI_MODEL_NAME", "deepseek-v4.1-flash")
    base = env.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    results = []
    with tempfile.TemporaryDirectory(prefix="syncore-reasoning-matrix-") as temporary:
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
        async with app.router.lifespan_context(app):
            service = app.state.providers
            runtime = app.state.coordinator.runtime
            for protocol in PROTOCOLS:
                provider_id = "reasoning-" + protocol
                service.create(
                    ProviderRecord(
                        id=provider_id,
                        name=provider_id,
                        protocol=protocol,
                        base_url=base,
                        models=[
                            ProviderModel(
                                id=model,
                                display_name=model,
                                context_window=131_072,
                                max_output_tokens=512,
                                application_context_window=131_072,
                                application_max_output_tokens=512,
                                input_modalities=["text"],
                                reasoning_levels=list(LEVELS),
                                default_reasoning_level="low",
                            )
                        ],
                    ),
                    env["OPENAI_API_KEY"],
                )
                for level in LEVELS:
                    workspace = root / f"workspace-{protocol}-{level}"
                    agent_home = root / f"agent-{protocol}-{level}"
                    workspace.mkdir(parents=True)
                    agent_home.mkdir(parents=True)
                    profile = SimpleNamespace(
                        id=f"profile-{protocol}-{level}",
                        workspace_id=f"workspace-{protocol}-{level}",
                        kind="default",
                        name=provider_id,
                        model=model,
                        provider_id=provider_id,
                        thinking=None,
                        reasoning_level=level,
                        prompt="直接回答用户，不调用工具。",
                        workspace=str(workspace),
                        agent_home=str(agent_home),
                    )
                    counts = Counter()
                    text = ""
                    usage = None
                    try:
                        request = await runtime.prepare_request(profile)
                        async for event in runtime.stream(
                            request,
                            f"conversation-{protocol}-{level}-{uuid4().hex}",
                            f"run-{protocol}-{level}-{uuid4().hex}",
                            "17*23 等于多少？只回复数值。",
                            None,
                        ):
                            event_type = str(event.get("type", "unknown"))
                            counts[event_type] += 1
                            if event_type == "text":
                                text += str(event.get("content", ""))
                            elif event_type == "usage":
                                usage = event.get("payload")
                        error = None
                    except Exception as exc:
                        error = safe_error(exc)
                    result = {
                        "protocol": protocol,
                        "level": level,
                        "events": dict(counts),
                        "text": text,
                        "usage": usage,
                        "error": error,
                    }
                    results.append(result)
                    print(json.dumps(result, ensure_ascii=False))
    failures = [item for item in results if item["error"] or "391" not in item["text"]]
    print(json.dumps({"cases": len(results), "failures": len(failures)}, ensure_ascii=False))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
