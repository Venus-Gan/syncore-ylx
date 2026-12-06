from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from config import Settings

logger = logging.getLogger("syncore.workbench.observability")

SOURCE = "workbench"


class DisabledObservability:
    """默认和降级路径：不创建客户端、不改请求、不执行 flush。"""

    enabled = False

    def annotate(self, request, *, run_context=None, runtime_request=None):
        return request

    def bind_agent(self, agent) -> None:
        return None

    async def flush(self, run_id: str | None = None) -> None:
        return None


class LangfuseObservability:
    """Host 侧 Langfuse 装配；客户端与 callback 均来自 Octop observability。"""

    enabled = True

    def __init__(self, tracer) -> None:
        self._tracer = tracer
        # 构造时完成可选依赖导入；失败由 create_observability 统一降级。
        self._callbacks = list(tracer.callbacks or [])

    def annotate(self, request, *, run_context=None, runtime_request=None):
        if not run_context or runtime_request is None:
            return request
        metadata = {
            "operation_id": str(run_context["operation_id"]),
            "run_id": str(run_context["run_id"]),
            "conversation_id": str(run_context["conversation_id"]),
            "workspace_id": str(runtime_request.workspace_id),
            "config_hash": str(runtime_request.config_hash),
            "source": SOURCE,
            "runtime_id": str(runtime_request.runtime_id),
            "runtime_revision": int(runtime_request.runtime_revision),
            "langfuse_session_id": str(run_context["conversation_id"]),
            "langfuse_user_id": "local-user",
        }
        try:
            enriched = replace(request, metadata={**dict(request.metadata or {}), **metadata})
            return self._tracer.enrich_request(enriched)
        except Exception as exc:
            _safe_warning("observability.langfuse.annotate_failed", exc=exc, run_id=metadata["run_id"])
            return request

    def bind_agent(self, agent) -> None:
        setter = getattr(agent, "set_langfuse_callbacks", None)
        if not callable(setter):
            return
        try:
            setter(self._callbacks)
        except Exception as exc:
            _safe_warning("observability.langfuse.bind_failed", exc=exc)

    async def flush(self, run_id: str | None = None) -> None:
        try:
            await self._tracer.flush_async()
        except Exception as exc:
            _safe_warning("observability.langfuse.flush_failed", exc=exc, run_id=run_id)


def create_observability(
    settings: Settings,
    secret_store=None,
    *,
    tracer_factory=None,
) -> DisabledObservability | LangfuseObservability:
    """按配置装配 Langfuse；任何初始化问题只降级，不影响 Host 启动或 Run。"""
    if not settings.langfuse_enabled:
        return DisabledObservability()

    try:
        public_key = _credential(
            settings.langfuse_public_key,
            settings.langfuse_public_key_ref,
            secret_store,
        )
        secret_key = _credential(
            settings.langfuse_secret_key,
            settings.langfuse_secret_key_ref,
            secret_store,
        )
    except Exception as exc:
        _safe_warning("observability.langfuse.init_failed", exc=exc, code="credential_unavailable")
        return DisabledObservability()

    missing = [name for name, value in (("public_key", public_key), ("secret_key", secret_key)) if not value]
    if missing:
        logger.warning(
            "langfuse disabled because credentials are incomplete",
            extra={
                "event": "observability.langfuse.disabled",
                "context": {"code": "credentials_missing", "fields": missing},
            },
        )
        return DisabledObservability()

    try:
        from octop_harness.observability import LangfuseConfig

        config = LangfuseConfig(
            enabled=True,
            public_key=public_key,
            secret_key=secret_key,
            host=settings.langfuse_host,
        )
        factory = tracer_factory
        if factory is None:
            from octop_harness.observability import LangfuseTracer

            factory = LangfuseTracer
        return LangfuseObservability(factory(config))
    except Exception as exc:
        _safe_warning("observability.langfuse.init_failed", exc=exc, code="client_unavailable")
        return DisabledObservability()


def _credential(direct: str | None, reference: str | None, secret_store) -> str:
    if direct and direct.strip():
        return direct.strip()
    if reference and secret_store is not None:
        value = secret_store.get(reference)
        if value:
            return str(value).strip()
    return ""


def _safe_warning(event: str, *, exc: Exception | None = None, **context: Any) -> None:
    safe_context = {key: value for key, value in context.items() if value is not None}
    if exc is not None:
        safe_context["error_type"] = type(exc).__name__
    logger.warning(
        "langfuse operation failed",
        extra={"event": event, "context": safe_context},
    )
