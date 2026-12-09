from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from fastapi.responses import StreamingResponse


def event_stream(request: Request, events: AsyncIterator[dict[str, Any]]) -> StreamingResponse:
    async def stream():
        async for event in events:
            if await request.is_disconnected():
                break
            if event["type"] == "heartbeat":
                yield ": heartbeat\n\n"
                continue
            data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            yield f"id: {event['run_id']}:{event['seq']}\nevent: {event['type']}\ndata: {data}\nretry: 1500\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
