from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from api import router
from config import Settings, get_settings
from conversations import ConversationService
from coordinator import RunCoordinator
from errors import WorkbenchError
from logging_setup import configure_logging, log_context, shutdown_logging
from migrations_runner import run_migrations
from providers import CredentialStore, ProviderService
from runtime_adapter import create_runtime
from store import WorkbenchStore
from workspaces import WorkspaceService

logger = logging.getLogger("syncore.workbench")


def create_app(settings: Settings | None = None, runtime=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_data_dir()
        log_file = configure_logging(settings)
        logger.info(
            "workbench starting",
            extra={
                "event": "workbench.starting",
                "context": {"data_dir": str(settings.data_dir), "log_file": str(log_file)},
            },
        )
        run_migrations(settings.resolved_database_url)
        settings.secure_database_file()
        store = WorkbenchStore(settings.resolved_database_url, settings.data_dir)
        store.ensure_bootstrap(settings.openai_model, settings.workspace_dir)
        credentials = CredentialStore(settings.data_dir)
        providers = ProviderService(settings.data_dir, credentials)
        app.state.workspaces = WorkspaceService(store.sessions, settings.data_dir, settings.openai_model)
        app.state.conversations = ConversationService(store.sessions)
        app.state.providers = providers
        interrupted = store.interrupt_active_runs()
        if interrupted:
            logger.info("recovered_interrupted_runs count=%s", interrupted)
        adapter = runtime or create_runtime(settings, providers)
        app.state.store = store
        app.state.coordinator = RunCoordinator(store, adapter, settings.event_buffer_size)
        app.state.settings = settings
        try:
            yield
        finally:
            logger.info("workbench stopping", extra={"event": "workbench.stopping"})
            await app.state.coordinator.close()
            store.engine.dispose()
            shutdown_logging()

    app = FastAPI(
        title="Syncore Workbench API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin, "http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        trace_id = request.headers.get("x-trace-id") or uuid.uuid4().hex
        started = time.perf_counter()
        with log_context(request_id=request_id, trace_id=trace_id):
            try:
                response = await call_next(request)
            except Exception:
                logger.exception(
                    "request failed",
                    extra={
                        "event": "http.request_failed",
                        "duration_ms": (time.perf_counter() - started) * 1000,
                        "context": {"method": request.method, "path": request.url.path},
                    },
                )
                raise
            response.headers["x-request-id"] = request_id
            response.headers["x-trace-id"] = trace_id
            logger.info(
                "request completed",
                extra={
                    "event": "http.request_completed",
                    "duration_ms": (time.perf_counter() - started) * 1000,
                    "context": {
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                    },
                },
            )
            return response

    @app.exception_handler(WorkbenchError)
    async def workbench_error(_request: Request, exc: WorkbenchError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message, "details": {}}},
        )

    app.include_router(router, prefix="/api")
    dist = Path(__file__).resolve().parents[2] / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="workbench-web")
    return app


app = create_app()
