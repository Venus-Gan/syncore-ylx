from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

from a2ui_projector import A2UIStreamProjector, part_payload
from approval_actions import build_resume_decisions, normalize_hitl_event
from artifacts import build_artifact_events
from domain.policy import allowed_tools_for_run
from domain.run_attempts import ResumeDecision
from errors import ConflictError
from reasoning import apply_reasoning_level
from runtime.octop.checkpoints import CheckpointStore
from runtime.octop.session_scope import drop_stale_resume_config, pin_resume_config
from runtime_events import ToolEventProjector, UsageEventProjector
from runtime_request import RuntimeRequest


class StreamProjector:
    """把 Octop chunk 投影为 Host runtime 事件，不读取 Host records。"""

    def __init__(self, projector: A2UIStreamProjector, observability):
        self.projector = projector
        self.observability = observability

    async def project(
        self,
        *,
        manager,
        entry,
        request: RuntimeRequest,
        providers: list[Any],
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: ResumeDecision | None,
    ) -> AsyncGenerator[dict[str, Any]]:
        from octop_harness import ChatRequest

        if providers:
            provider = (
                providers[0]
                if request.provider_id is None
                else next(item for item in providers if item.id == request.provider_id)
            )
            model = provider.get_model(request.model)
            if model is None:
                raise RuntimeError(f"Provider {provider.name} 中不存在模型 {request.model}")
            model_factory = getattr(manager.get_agent(entry.agent_id).agent, "model_factory", None)
            if model_factory is not None:
                chat_model = model_factory.get_chat_model(f"{provider.id}/{model.id}")
                apply_reasoning_level(chat_model, provider.protocol, model.api_mode, request.reasoning_level)
        elif request.reasoning_level is not None:
            raise RuntimeError("无法应用 reasoning_level：缺少 Provider 配置")

        position = getattr(resume_decision, "checkpoint", None)
        if resume_decision and position is None:
            # 无 Host 断点的恢复只能依赖运行时缓存；不属于当前 Attempt 的缓存
            # 必须丢弃，宁可让 Shell 在裸配置下失败关闭，也不跨 Attempt 复用。
            agent = manager.get_agent(entry.agent_id).agent
            drop_stale_resume_config(agent, conversation_id, request.event_attempt_id)
            decisions = build_resume_decisions(resume_decision)
            chunks = manager.resume_hitl(entry.agent_id, conversation_id, decisions)
        else:
            configurable: dict[str, Any] = {}
            if request.allow_shell and request.run_context:
                configurable["host_shell"] = {
                    "run_id": str(request.run_context.get("run_id") or ""),
                    "invocation_id": request.run_context.get("invocation_id"),
                    "main_thread_id": conversation_id if not request.run_context.get("invocation_id") else None,
                    "attempt_id": str(request.event_attempt_id or ""),
                    "conversation_id": str(request.run_context.get("conversation_id") or ""),
                    "workspace_id": request.workspace_id,
                }
            if request.allow_ask_expert:
                configurable["host_ask_expert"] = {
                    "run_id": run_id,
                    "attempt_id": request.event_attempt_id,
                    "conversation_id": conversation_id,
                    "workspace_id": request.workspace_id,
                    "operation_id": str((request.run_context or {}).get("operation_id") or ""),
                    "memory_namespace": request.resolved_memory_namespace,
                    "scope_kind": "workspace",
                    "main_agent": True,
                }
            chat_request = ChatRequest(
                messages=message or "",
                thread_id=conversation_id,
                user="local-user",
                source="workbench",
                model=request.model_ref,
                allowed_tools=list(allowed_tools_for_run(allow_shell=request.allow_shell)),
                configurable=configurable or None,
            )
            chat_request = self.observability.annotate(
                chat_request,
                run_context=request.run_context,
                runtime_request=request,
            )
            if position is None:
                chunks = manager.stream(entry.agent_id, chat_request)
            else:
                agent = manager.get_agent(entry.agent_id).agent
                if (
                    await CheckpointStore.paused(
                        agent,
                        conversation_id,
                        run_id=run_id,
                        attempt_id=request.event_attempt_id,
                    )
                    != position
                ):
                    raise ConflictError("resume_checkpoint_changed", "审批后断点已变化")
                # 进程内旧配置不能跨 Attempt 使用；以新身份构造配置并固定确切位置。
                config = chat_request.to_runnable_config()
                config["configurable"].update(
                    checkpoint_id=position.checkpoint_id, checkpoint_ns=position.checkpoint_ns
                )
                # 同一份配置既是本轮恢复依据，也是再次暂停后普通 HITL 恢复的依据：
                # 不回写缓存会让下一轮读到上一 Attempt 的 host_shell 身份。
                pin_resume_config(agent, conversation_id, config)
                chunks = manager.resume_hitl(entry.agent_id, conversation_id, build_resume_decisions(resume_decision))
        a2ui_stream = None
        if request.a2ui_enabled:
            processor = self.projector.generator.create_processor(
                {"1.0": {"supportedCatalogIds": self.projector.catalog_ids}}
            )
            a2ui_stream = entry.a2ui_streams.get(conversation_id)
            if a2ui_stream is None:
                a2ui_stream = processor.open_stream(after_rejected_block="continue")
                entry.a2ui_streams[conversation_id] = a2ui_stream
        tool_events = ToolEventProjector()
        usage_events = UsageEventProjector()
        hitl_event: dict[str, Any] | None = None
        completed = False

        def a2ui_parts(parts):
            for part in parts:
                projected = part_payload(part)
                if projected["kind"] == "text":
                    yield {"type": "text", "content": projected["text"]}
                elif projected["kind"] == "a2ui":
                    yield {"type": "a2ui", "messages": projected["messages"]}
                else:
                    yield {"type": "a2ui_error", "message": projected["message"]}

        try:
            async for chunk in chunks:
                if not isinstance(chunk, dict):
                    content = getattr(chunk, "content", None)
                    if content:
                        yield {"type": "text", "content": str(content)}
                    continue
                chunk_type = chunk.get("type")
                if chunk_type == "reasoning":
                    content = str(chunk.get("content", ""))
                    if content:
                        yield {"type": "reasoning", "content": content}
                elif chunk_type == "token":
                    content = str(chunk.get("content", ""))
                    if a2ui_stream is None:
                        if content:
                            yield {"type": "text", "content": content}
                    else:
                        for event in a2ui_parts(a2ui_stream.feed(content)):
                            yield event
                elif chunk_type == "tool_call_chunk":
                    for event in tool_events.feed_chunk(chunk):
                        yield event
                elif chunk_type == "tool_result":
                    messages = chunk.get("messages")
                    if isinstance(messages, dict):
                        messages = [messages]
                    for event in tool_events.finish_result(list(messages or [])):
                        yield event
                elif chunk_type == "usage":
                    usage = usage_events.add(chunk)
                    if usage is not None:
                        yield {"type": "usage", "payload": usage}
                elif chunk_type == "hitl_required":
                    normalized = normalize_hitl_event(chunk, fallback_id=run_id)
                    # LangGraph 的 interrupt checkpoint 在流结束后才稳定；提前关闭会让
                    # resume 从模型节点重跑并再次中断。这里先排空剩余快照再交给 Host。
                    async for remaining in chunks:
                        if not isinstance(remaining, dict):
                            continue
                        remaining_type = remaining.get("type")
                        if remaining_type == "usage":
                            usage = usage_events.add(remaining)
                            if usage is not None:
                                yield {"type": "usage", "payload": usage}
                        elif remaining_type == "tool_call_chunk":
                            for event in tool_events.feed_chunk(remaining):
                                yield event
                        elif remaining_type == "tool_result":
                            messages = remaining.get("messages")
                            if isinstance(messages, dict):
                                messages = [messages]
                            for event in tool_events.finish_result(list(messages or [])):
                                yield event
                    actions = normalized["internal"]["request"].get("action_requests") or []
                    hitl_event = {
                        "tool_call_ids": [
                            tool_events.approval_call_id(action) if isinstance(action, dict) else None
                            for action in actions
                        ],
                        "type": "hitl_required",
                        **normalized["public"],
                        "risk": normalized["risk"],
                        "internal": normalized["internal"],
                        "action_payload": normalized["action_payload"],
                    }
                    break
            if hitl_event is not None:
                if request.event_attempt_id and hasattr(manager, "get_agent"):
                    hitl_event["checkpoint"] = await CheckpointStore.paused(
                        manager.get_agent(entry.agent_id).agent, conversation_id, hitl_event
                    )
                yield hitl_event
                return
            for event in tool_events.close():
                yield event
            if a2ui_stream is not None:
                for event in a2ui_parts(a2ui_stream.close()):
                    yield event
            agent_entry = manager.get_agent(entry.agent_id)
            pop_changes = getattr(agent_entry.agent, "pop_file_changes", None)
            changes = pop_changes(conversation_id) if callable(pop_changes) else []
            for artifact in build_artifact_events(request.workspace_dir, request.agent_home, changes):
                yield artifact
            completed = True
        finally:
            if a2ui_stream is not None and hitl_event is None:
                entry.a2ui_streams.pop(conversation_id, None)
            if not completed and hitl_event is None:
                agent_entry = manager.get_agent(entry.agent_id)
                discard_changes = getattr(agent_entry.agent, "discard_file_changes", None)
                if callable(discard_changes):
                    discard_changes(conversation_id)
            # 成功、异常、取消与 HITL 暂停都在生成器关闭时结算本轮观测数据；
            # flush 失败由 observability 自行降级，不能改变 Run 终态。
            try:
                if close := getattr(chunks, "aclose", None):
                    await close()
            finally:
                await self.observability.flush(run_id)
