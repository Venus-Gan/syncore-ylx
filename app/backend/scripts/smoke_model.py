from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from config import Settings  # noqa: E402
from db_models import LegacyProfileRecord  # noqa: E402
from observability import DisabledObservability  # noqa: E402
from runtime_adapter import OctopRuntime  # noqa: E402


async def main() -> None:
    settings = Settings(runtime="octop")
    if not settings.openai_api_key:
        raise SystemExit("未配置 OPENAI_API_KEY；请在 app/backend/.env 本机文件中设置")
    workspace = settings.data_dir / "model-smoke"
    workspace.mkdir(parents=True, exist_ok=True)
    profile = LegacyProfileRecord(
        name="model-smoke",
        model=settings.openai_model,
        prompt="你是本地工作台连通性检查 Agent，只使用简短中文纯文本回答。",
        workspace=str(workspace),
    )
    runtime = OctopRuntime(settings, object(), DisabledObservability())
    text = []
    try:
        async for event in runtime.stream(
            profile,
            "model-smoke-conversation",
            "model-smoke-run",
            "只回复一句：工作台真实模型连接成功。不要生成表格或调用工具。",
            None,
        ):
            if event["type"] == "text":
                text.append(event["content"])
            elif event["type"] == "hitl_required":
                raise RuntimeError("Smoke 不应请求工具审批")
        answer = "".join(text).strip()
        if not answer:
            raise RuntimeError("真实模型没有返回文本")
        print("REAL_MODEL_SMOKE=PASS")
        print("RESPONSE=" + answer[:160])
    finally:
        await runtime.close()


if __name__ == "__main__":
    asyncio.run(main())
