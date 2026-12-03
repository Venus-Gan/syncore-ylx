from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from api import router
from config import Settings, get_settings
from coordinator import RunCoordinator
from migrations_runner import run_migrations
from runtime_adapter import create_runtime
from store import WorkbenchError, WorkbenchStore

logger = logging.getLogger("syncore.workbench")


def create_app(settings: Settings | None = None, runtime=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        store = WorkbenchStore(settings.resolved_database_url)
        run_migrations(settings.resolved_database_url)
        workspace = settings.data_dir / "default"
        workspace.mkdir(parents=True, exist_ok=True)
        store.ensure_default(settings.openai_model, workspace)
        interrupted = store.interrupt_active_runs()
        if interrupted:
            logger.info("recovered_interrupted_runs count=%s", interrupted)
        adapter = runtime or create_runtime(settings)
        app.state.store = store
        app.state.coordinator = RunCoordinator(store, adapter, settings.event_buffer_size)
        app.state.settings = settings
        try:
            yield
        finally:
            await app.state.coordinator.close()
            store.engine.dispose()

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
        request_id = uuid.uuid4().hex
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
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
