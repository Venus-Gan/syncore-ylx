from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from api import WORKSPACE_PICK_PATH, router
from application.sqlite_write_worker import SQLiteWriteWorker
from composition import build_services, build_toolchain_resolver
from config import Settings, get_settings
from contract_gate import (
    ContractGateError,
    assert_precontract_schema,
    cleanup_guidance,
    cleanup_manifest_exists,
    contract_guidance,
)
from conversations import ConversationService
from coordinator import RunCoordinator
from errors import WorkbenchError
from local_security import (
    LocalApiSecurityMiddleware,
    LocalSecurityState,
    SlidingWindowRateLimiter,
    allowed_local_origins,
    load_or_create_local_token,
)
from logging_setup import configure_logging, log_context, shutdown_logging
from migration_revisions import CONTRACT_REVISION, FUNCTIONAL_HEAD, REVISION_0017, is_at_or_after
from migrations_runner import current_migration_revision, run_migrations
from observability import create_observability
from providers import ProviderService
from runtime_adapter import create_runtime
from secret_store import SecretStore
from store import WorkbenchStore
from workspaces import WorkspaceService

logger = logging.getLogger("syncore.workbench")


def create_app(settings: Settings | None = None, runtime=None) -> FastAPI:
    settings = settings or get_settings()
    allowed_origins = allowed_local_origins(settings.web_origin)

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
        app.state.local_security = LocalSecurityState(
            token=load_or_create_local_token(settings.data_dir),
            allowed_origins=allowed_origins,
            max_request_body_bytes=settings.max_request_body_bytes,
            rate_limit_requests=settings.rate_limit_requests,
            rate_limit_window_seconds=settings.rate_limit_window_seconds,
        )
        app.state.rate_limiter = SlidingWindowRateLimiter(
            settings.rate_limit_requests,
            settings.rate_limit_window_seconds,
        )
        logger.info(
            "local API security ready",
            extra={"event": "local_api.ready", "context": {"bind_host": settings.bind_host}},
        )
        database_url = settings.resolved_database_url
        revision = current_migration_revision(database_url)
        if not is_at_or_after(revision, REVISION_0017):
            # 只升到 0017；0018 是不可逆契约删除，普通启动永远不越过。
            run_migrations(database_url, REVISION_0017)
            revision = REVISION_0017
        if is_at_or_after(revision, CONTRACT_REVISION):
            if cleanup_manifest_exists(settings.data_dir):
                # 0018 已完成但上次旧 Home 清理未完成；无同一闸门时不得自动重试。
                raise ContractGateError("h2_contract_cleanup_pending", cleanup_guidance(settings.data_dir))
            # 0018 之后是普通功能迁移；已过 contract 的库在启动时继续到功能 head。
            run_migrations(database_url, FUNCTIONAL_HEAD)
        elif settings.h2_precontract_acceptance:
            # 显式 pre-contract 验收只允许在恢复出来的 0017 E0 副本上运行；
            # 不应用 0018，也不删除旧 Home。旧 0017 缺 review 字段时必须先 contract
            # 补列或从备份重建，不能带着无法读取 Run 的 schema 跑 E4。
            assert_precontract_schema(database_url)
            logger.warning(
                "H2 pre-contract acceptance mode enabled; 0018 will not be applied",
                extra={"event": "h2.precontract_acceptance", "context": {"revision": revision}},
            )
        else:
            # 空库与旧库一视同仁：普通启动停留在 0017，由显式 contract 命令继续。
            raise ContractGateError("h2_contract_approval_required", contract_guidance(settings.data_dir))
        settings.secure_database_file()
        store = WorkbenchStore(database_url, settings.data_dir)
        store.ensure_bootstrap(settings.openai_model, settings.workspace_dir)
        sqlite_write_worker = SQLiteWriteWorker(max_workers=1, max_pending=64)
        app.state.sqlite_write_worker = sqlite_write_worker
        secrets = SecretStore(
            settings.data_dir,
            mode=settings.secret_store,
            environment=settings.environment,
        )
        if secrets.status.warning:
            logger.warning(
                "secret store diagnostic",
                extra={"event": "secret_store.diagnostic", "context": {"warning": secrets.status.warning}},
            )
        providers = ProviderService(store, secrets)
        try:
            providers.import_legacy_config()
        except WorkbenchError as exc:
            logger.error(
                "provider legacy import failed",
                extra={
                    "event": "provider_import.failed",
                    "context": {"code": exc.code, "message": exc.message},
                },
            )
            raise
        app.state.workspaces = WorkspaceService(store.sessions, settings.data_dir, settings.openai_model)
        app.state.conversations = ConversationService(store.sessions)
        app.state.providers = providers
        app.state.secret_store = secrets
        interrupted = store.interrupt_active_runs()
        if interrupted:
            logger.info("recovered_interrupted_runs count=%s", interrupted)
        observability = create_observability(settings, secrets)
        adapter = runtime or create_runtime(settings, providers, observability)
        app.state.store = store
        app.state.observability = observability
        app.state.coordinator = RunCoordinator(
            store,
            adapter,
            settings.event_buffer_size,
            ask_expert_timeout_seconds=settings.ask_expert_timeout_seconds,
            toolchain_resolver=build_toolchain_resolver(settings),
            sqlite_write_worker=sqlite_write_worker,
        )
        app.state.services = build_services(
            store=store,
            workspaces=app.state.workspaces,
            conversations=app.state.conversations,
            providers=providers,
            secret_store=lambda: app.state.secret_store,
            coordinator=app.state.coordinator,
            settings=settings,
            sqlite_write_worker=sqlite_write_worker,
        )
        await app.state.coordinator.recover_interrupted_change_sets()
        app.state.settings = settings
        try:
            yield
        finally:
            logger.info("workbench stopping", extra={"event": "workbench.stopping"})
            await app.state.coordinator.close()
            await app.state.sqlite_write_worker.close()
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
        allow_origins=sorted(allowed_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Syncore-Token", "X-Request-Id", "X-Trace-Id"],
        expose_headers=["X-Request-Id", "X-Trace-Id"],
    )
    # 最后添加，确保安全拒绝先于 CORS 预检；拒绝响应自行补 CORS 头。
    app.add_middleware(LocalApiSecurityMiddleware)

    @app.middleware("http")
    async def removed_legacy_profile_api(request: Request, call_next):
        # 07 已删除旧路由；静态前端 mount 会把 PATCH/DELETE 变成 405，这里统一为 404。
        # 路径字符串是历史迁移契约，保留用于拒绝旧调用方。
        path = request.url.path
        if path == "/api/workbench/profiles" or path.startswith("/api/workbench/profiles/"):
            return JSONResponse(
                status_code=404,
                content={"error": {"code": "not_found", "message": "Not Found", "details": {}}},
            )
        return await call_next(request)

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        from logging_setup import http_correlation_ids, http_log_path

        request_id, operation_id, trace_id = http_correlation_ids(request.headers)
        request_id = request_id or "req_" + uuid.uuid4().hex
        trace_id = trace_id or uuid.uuid4().hex
        started = time.perf_counter()

        def request_log_ids() -> dict:
            ids = getattr(request.state, "log_ids", {})
            return {**ids, "operation_id": operation_id or ids.get("operation_id")}

        with log_context(request_id=request_id, operation_id=operation_id, trace_id=trace_id):
            try:
                path = request.url.path
                # 目录选择器等待用户交互，不受普通 API 请求超时约束；其余 /api 请求保持原超时。
                if path.startswith("/api") and not path.endswith("/events") and path != WORKSPACE_PICK_PATH:
                    async with asyncio.timeout(settings.request_timeout_seconds):
                        response = await call_next(request)
                else:
                    response = await call_next(request)
            except TimeoutError:
                logger.warning(
                    "request timed out",
                    extra={
                        **request_log_ids(),
                        "event": "http.request_timeout",
                        "duration_ms": (time.perf_counter() - started) * 1000,
                        "context": {"method": request.method, "path": http_log_path(request.scope)},
                    },
                )
                response = JSONResponse(
                    status_code=504,
                    content={"error": {"code": "request_timeout", "message": "请求处理超时", "details": {}}},
                )
            except Exception:
                logger.exception(
                    "request failed",
                    extra={
                        **request_log_ids(),
                        "event": "http.request_failed",
                        "duration_ms": (time.perf_counter() - started) * 1000,
                        "context": {"method": request.method, "path": http_log_path(request.scope)},
                    },
                )
                raise
            response.headers["x-request-id"] = request_id
            response.headers["x-trace-id"] = trace_id
            logger.info(
                "request completed",
                extra={
                    **request_log_ids(),
                    "event": "http.request_completed",
                    "duration_ms": (time.perf_counter() - started) * 1000,
                    "context": {
                        "method": request.method,
                        "path": http_log_path(request.scope),
                        "status": response.status_code,
                    },
                },
            )
            return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/workbench/workspace-experts"):
            for error in exc.errors():
                location = error.get("loc", ())
                if len(location) >= 2 and location[0] == "body" and location[1] == "config_overrides":
                    return JSONResponse(
                        status_code=422,
                        content={
                            "error": {
                                "code": "workspace_expert_config_invalid",
                                "message": error.get("msg", "config_overrides 无效"),
                                "details": {},
                            }
                        },
                    )
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(WorkbenchError)
    async def workbench_error(_request: Request, exc: WorkbenchError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message, "details": {}}},
        )

    app.include_router(router, prefix="/api")
    dist = settings.web_dist or Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="workbench-web")
    return app


app = create_app()
