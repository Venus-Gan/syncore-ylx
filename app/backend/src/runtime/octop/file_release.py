"""仅在 Octop 确实调用文件工具时领取单项放行。"""

import uuid

from langchain.agents.middleware import AgentMiddleware
from octop_harness.middleware.runtime import current_configurable

from application.runs.ports import budget_gate, file_release, track_call
from domain.policy import HITL_TOOL_NAMES
from domain.side_effect import file_arguments_hash
from errors import WorkbenchError
from runtime_events import tool_started_payload


class FileReleaseMiddleware(AgentMiddleware):
    async def awrap_model_call(self, request, handler):
        with track_call():
            gate = budget_gate.get()
            call_id = f"model:{uuid.uuid4().hex}"
            if gate is not None:
                gate("reserve", "model", call_id)
            return await handler(request)

    async def awrap_tool_call(self, request, handler):
        with track_call():
            return await self._dispatch(request, handler)

    async def _dispatch(self, request, handler):
        call = request.tool_call
        if call["name"] not in HITL_TOOL_NAMES and call["name"] not in ("ask_expert", "shell"):
            gate = budget_gate.get()
            if gate is not None:
                call_id = f"tool:{call.get('id', call['name'])}"
                gate("reserve", "tool", call_id)
                try:
                    return await handler(request)
                finally:
                    gate("settle", "tool", call_id)
        if call["name"] in HITL_TOOL_NAMES:
            release = file_release.get()
            if release is None:
                raise WorkbenchError("approval_target_mismatch", "缺少文件工具放行上下文")
            thread_id = current_configurable(request).get("thread_id")
            payload = tool_started_payload(call["name"], call["id"], call["args"])
            await release(thread_id, payload, file_arguments_hash(call["args"]))
        return await handler(request)
