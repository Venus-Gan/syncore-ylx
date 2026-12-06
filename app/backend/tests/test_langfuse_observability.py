from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
from octop_harness.request import ChatRequest

from config import Settings
from observability import DisabledObservability, LangfuseObservability, create_observability
from runtime_adapter import OctopRuntime, _RuntimeEntry
from runtime_request import RuntimeRequest

PUBLIC_KEY = "pk-lf-public-must-not-leak"
SECRET_KEY = "sk-lf-secret-must-not-leak"


class FakeTracer:
    def __init__(self, config=None, *, flush_error=None, bind_error=None):
        self.config = config
        self.flushes = 0
        self.flush_error = flush_error
        self.bind_error = bind_error
        self.requests = []

    @property
    def callbacks(self):
        if self.bind_error is not None:
            raise self.bind_error
        return ["octop-callback"]

    def enrich_request(self, request):
        if self.bind_error is not None:
            raise self.bind_error
        self.requests.append(request)
        return request

    async def flush_async(self):
        self.flushes += 1
        if self.flush_error is not None:
            raise self.flush_error


class FakeSecretStore:
    def __init__(self, values):
        self.values = values

    def get(self, ref):
        return self.values.get(ref)


class FakeAgent:
    def __init__(self):
        self.callbacks = None

    def set_langfuse_callbacks(self, callbacks):
        self.callbacks = callbacks

    def pop_file_changes(self, thread_id):
        return []

    def discard_file_changes(self, thread_id):
        return None


class FakeManager:
    def __init__(self, *, error=False):
        self.agent = FakeAgent()
        self.error = error
        self.closed = False

    def stream(self, agent_id, request):
        async def chunks():
            yield {"type": "token", "content": "ok"}
            if self.error:
                raise RuntimeError(f"report failed {PUBLIC_KEY} {SECRET_KEY}")

        return chunks()

    def get_agent(self, agent_id):
        return SimpleNamespace(agent=self.agent)

    async def aclose(self):
        self.closed = True


class RecordingObservability:
    enabled = True

    def __init__(self):
        self.annotated = []
        self.bound = []
        self.flushes = []

    def annotate(self, request, *, run_context=None, runtime_request=None):
        self.annotated.append((run_context, runtime_request))
        return request

    def bind_agent(self, agent):
        self.bound.append(agent)

    async def flush(self, run_id=None):
        self.flushes.append(run_id)


def make_request(*, a2ui_enabled=False):
    return RuntimeRequest(
        runtime_id="runtime-a",
        workspace_id="workspace-a",
        workspace_dir="D:/workspace",
        agent_home="D:/agent",
        system_prompt="prompt",
        provider_id=None,
        model="model-a",
        thinking=False,
        runtime_revision=7,
        config_hash="a" * 64,
        a2ui_enabled=a2ui_enabled,
        run_context={
            "operation_id": "operation-a",
            "run_id": "run-a",
            "conversation_id": "conversation-a",
        },
    )


def make_runtime(observability):
    settings = Settings(_env_file=None, runtime="octop", stream_delay=0)
    runtime = OctopRuntime(settings, SimpleNamespace(), observability=observability)
    runtime._provider_configs = lambda request: ([], {}, None, "model-a")

    async def ensure_agent(request, providers, fingerprints):
        return _RuntimeEntry(
            agent_id="agent-a",
            config_hash=request.config_hash,
            runtime_revision=request.runtime_revision,
            provider_fingerprints={},
        )

    runtime._ensure_agent = ensure_agent
    return runtime


def test_langfuse_disabled_by_default_without_constructing_tracer():
    settings = Settings(_env_file=None, langfuse_enabled=False)
    observability = create_observability(
        settings,
        tracer_factory=lambda config: pytest.fail("Langfuse tracer must not be constructed"),
    )
    assert isinstance(observability, DisabledObservability)


def test_langfuse_standard_environment_names_are_supported(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_HOST", "http://langfuse.env")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", PUBLIC_KEY)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", SECRET_KEY)
    settings = Settings(_env_file=None)
    assert settings.langfuse_enabled is True
    assert settings.langfuse_host == "http://langfuse.env"
    assert settings.langfuse_public_key == PUBLIC_KEY
    assert settings.langfuse_secret_key == SECRET_KEY


def test_enabled_langfuse_reads_env_or_secret_store_and_uses_octop_config():
    settings = Settings(
        _env_file=None,
        langfuse_enabled=True,
        langfuse_host="http://langfuse.local",
        langfuse_public_key_ref="langfuse-public",
        langfuse_secret_key_ref="langfuse-secret",
    )
    secret_store = FakeSecretStore({"langfuse-public": PUBLIC_KEY, "langfuse-secret": SECRET_KEY})
    created = []

    def factory(config):
        tracer = FakeTracer(config)
        created.append(tracer)
        return tracer

    observability = create_observability(settings, secret_store, tracer_factory=factory)
    assert isinstance(observability, LangfuseObservability)
    assert created[0].config.configured is True
    assert created[0].config.public_key == PUBLIC_KEY
    assert created[0].config.secret_key == SECRET_KEY
    assert created[0].config.host == "http://langfuse.local"


def test_missing_credentials_degrade_without_exposing_values(caplog):
    caplog.set_level(logging.WARNING)
    settings = Settings(_env_file=None, langfuse_enabled=True)
    observability = create_observability(
        settings,
        FakeSecretStore({}),
        tracer_factory=lambda config: pytest.fail("incomplete config must not create a client"),
    )
    assert isinstance(observability, DisabledObservability)
    payload = caplog.records[-1]
    assert payload.event == "observability.langfuse.disabled"
    assert payload.context == {"code": "credentials_missing", "fields": ["public_key", "secret_key"]}


def test_initialization_failure_is_safe_and_isolated(caplog):
    caplog.set_level(logging.WARNING)
    settings = Settings(
        _env_file=None,
        langfuse_enabled=True,
        langfuse_public_key=PUBLIC_KEY,
        langfuse_secret_key=SECRET_KEY,
    )

    def broken_factory(config):
        raise RuntimeError(f"cannot initialize {config.public_key} {config.secret_key}")

    observability = create_observability(settings, tracer_factory=broken_factory)
    assert isinstance(observability, DisabledObservability)
    rendered = "\n".join(record.getMessage() + json.dumps(record.__dict__, default=str) for record in caplog.records)
    assert PUBLIC_KEY not in rendered
    assert SECRET_KEY not in rendered
    assert caplog.records[-1].event == "observability.langfuse.init_failed"


def test_run_metadata_and_resume_identity_are_attached_to_request():
    tracer = FakeTracer()
    observability = LangfuseObservability(tracer)
    request = make_request()
    first = observability.annotate(
        ChatRequest(messages="hello", thread_id="conversation-a"),
        run_context=request.run_context,
        runtime_request=request,
    )
    resumed = observability.annotate(
        ChatRequest(messages="resume", thread_id="conversation-a"),
        run_context=request.run_context,
        runtime_request=request,
    )
    required = {
        "operation_id": "operation-a",
        "run_id": "run-a",
        "conversation_id": "conversation-a",
        "workspace_id": "workspace-a",
        "config_hash": "a" * 64,
        "source": "workbench",
        "runtime_revision": 7,
    }
    assert {key: first.metadata[key] for key in required} == required
    assert first.metadata["langfuse_session_id"] == "conversation-a"
    assert first.metadata["run_id"] == resumed.metadata["run_id"]
    assert first.metadata["langfuse_session_id"] == resumed.metadata["langfuse_session_id"]
    serialized = json.dumps(first.metadata)
    assert PUBLIC_KEY not in serialized
    assert SECRET_KEY not in serialized


async def test_octop_agent_receives_callbacks_and_stream_metadata():
    tracer = FakeTracer()
    observability = LangfuseObservability(tracer)
    runtime = make_runtime(observability)
    manager = FakeManager()
    runtime._manager_instance = lambda: manager
    request = make_request()
    observability.bind_agent(manager.agent)

    events = [event async for event in runtime.stream(request, "conversation-a", "run-a", "hi", None)]
    assert events == [{"type": "text", "content": "ok"}]
    assert manager.agent.callbacks == ["octop-callback"]
    assert tracer.requests[0].metadata["run_id"] == "run-a"
    assert tracer.requests[0].metadata["operation_id"] == "operation-a"
    assert tracer.flushes == 1


async def test_stream_error_and_cancel_still_flush():
    observability = RecordingObservability()

    manager = FakeManager(error=True)
    runtime = make_runtime(observability)
    runtime._manager_instance = lambda: manager
    with pytest.raises(RuntimeError):
        async for _event in runtime.stream(make_request(), "conversation-a", "run-a", "hi", None):
            pass
    assert observability.flushes == ["run-a"]

    manager = FakeManager()
    runtime = make_runtime(observability)
    runtime._manager_instance = lambda: manager
    stream = runtime.stream(make_request(), "conversation-b", "run-b", "hi", None)
    assert (await stream.__anext__())["type"] == "text"
    await stream.aclose()
    assert observability.flushes[-1] == "run-b"


async def test_runtime_close_flushes_even_when_manager_close_fails():
    class BrokenManager(FakeManager):
        async def aclose(self):
            raise RuntimeError(f"close failed {PUBLIC_KEY} {SECRET_KEY}")

    observability = RecordingObservability()
    runtime = make_runtime(observability)
    runtime._manager = BrokenManager()
    with pytest.raises(RuntimeError):
        await runtime.close()
    assert observability.flushes == [None]


def test_metadata_failure_does_not_change_the_runtime_request(caplog):
    caplog.set_level(logging.WARNING)

    class BrokenTracer(FakeTracer):
        def enrich_request(self, request):
            raise RuntimeError(f"metadata failed {PUBLIC_KEY} {SECRET_KEY}")

    observability = LangfuseObservability(BrokenTracer())
    request = make_request()
    original = ChatRequest(messages="hello", thread_id="conversation-a")
    annotated = observability.annotate(
        original,
        run_context=request.run_context,
        runtime_request=request,
    )
    assert annotated is original
    rendered = "\n".join(record.getMessage() + json.dumps(record.__dict__, default=str) for record in caplog.records)
    assert PUBLIC_KEY not in rendered
    assert SECRET_KEY not in rendered
    assert caplog.records[-1].event == "observability.langfuse.annotate_failed"


async def test_flush_failure_never_leaks_credentials_or_raises(caplog):
    caplog.set_level(logging.WARNING)
    tracer = FakeTracer(flush_error=RuntimeError(f"flush failed {PUBLIC_KEY} {SECRET_KEY}"))
    observability = LangfuseObservability(tracer)
    await observability.flush("run-a")
    rendered = "\n".join(record.getMessage() + json.dumps(record.__dict__, default=str) for record in caplog.records)
    assert PUBLIC_KEY not in rendered
    assert SECRET_KEY not in rendered
    assert caplog.records[-1].event == "observability.langfuse.flush_failed"
