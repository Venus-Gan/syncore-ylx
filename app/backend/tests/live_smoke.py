"""使用本地 .env 执行真实 Octop 装配 smoke；默认不被 pytest 收集。"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from config import Settings  # noqa: E402
from main import create_app  # noqa: E402


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="syncore-live-smoke-") as temporary:
        root = Path(temporary)
        settings = Settings(
            data_dir=root / "data",
            workspace_dir=root / "workspace",
            runtime="octop",
        )
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            store = app.state.store
            coordinator = app.state.coordinator
            conversation = store.list_conversations()[0]
            run, replay = await coordinator.admit_run(
                conversation.id,
                "live-smoke-operation-0001",
                "这是一次数值装配检查，请只回复 OK。",
            )
            assert not replay
            request = coordinator.runtime.request_from_run(run, store.runtime_identity_for_conversation(conversation))
            counts: Counter[str] = Counter()
            text_length = 0
            async for event in coordinator.runtime.stream(
                request,
                conversation.id,
                run.id,
                "这是一次数值装配检查，请只回复 OK。",
                None,
            ):
                event_type = str(event.get("type", "unknown"))
                counts[event_type] += 1
                if event_type == "text":
                    text_length += len(str(event.get("content", "")))
            assert text_length > 0, "真实模型没有返回正文"
            print(
                json.dumps(
                    {
                        "model": request.model,
                        "thinking": request.thinking,
                        "events": dict(sorted(counts.items())),
                        "text_length": text_length,
                        "snapshot_config_hash_length": len(run.config_hash),
                    },
                    ensure_ascii=False,
                )
            )


if __name__ == "__main__":
    asyncio.run(main())
