"""Сборка FastAPI-приложения.

Запуск: verdict api (см. verdict/cli.py).
Фабрика, а не готовый объект: импорт модуля не настраивает логи и Sentry.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from verdict.config import Settings, get_settings
from verdict.core.db import make_engine, make_sessionmaker
from verdict.core.errors import install_error_handlers
from verdict.core.ids import new_id
from verdict.core.logging import configure_logging
from verdict.core.sentry import init_sentry
from verdict.modules.analysis.router import router as analysis_router
from verdict.modules.assistant.router import router as assistant_router
from verdict.modules.assistant.router import start_router as assistant_start_router
from verdict.modules.auth.router import router as auth_router
from verdict.modules.catalog.router import router as catalog_router
from verdict.modules.history.router import router as history_router
from verdict.modules.org.router import router as org_router
from verdict.modules.reports.router import router as reports_router
from verdict.modules.system.router import router as system_router
from verdict.modules.tests.launch_router import router as launch_router
from verdict.modules.tests.review_router import router as review_router
from verdict.modules.tests.router import router as tests_router
from verdict.modules.warehouse.router import router as warehouse_router
from verdict.worker import app as queue_app

log = structlog.get_logger(__name__)

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    engine = make_engine(settings)
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)
    app.state.queue = queue_app
    # api только ставит задачи; открытый пул очереди нужен для defer и /ready.
    async with queue_app.open_async():
        log.info("api_started", deployment_mode=settings.deployment_mode.value)
        yield
    await engine.dispose()


async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = request.headers.get("x-request-id") or str(new_id())
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = time.perf_counter()
    response = await call_next(request)
    # Путь без строки запроса: в ней бывают токены приглашений и сброса пароля.
    log.info(
        "http_request",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    response.headers["x-request-id"] = request_id
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    init_sentry(settings, component="api")

    app = FastAPI(
        title="Verdict API",
        version="0.1.0",
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    app.state.settings = settings

    app.middleware("http")(request_context)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)

    app.include_router(system_router)
    app.include_router(auth_router, prefix=API_PREFIX)
    app.include_router(org_router, prefix=API_PREFIX)
    app.include_router(warehouse_router, prefix=API_PREFIX)
    app.include_router(catalog_router, prefix=API_PREFIX)
    app.include_router(tests_router, prefix=API_PREFIX)
    app.include_router(review_router, prefix=API_PREFIX)
    app.include_router(launch_router, prefix=API_PREFIX)
    app.include_router(assistant_router, prefix=API_PREFIX)
    app.include_router(assistant_start_router, prefix=API_PREFIX)
    app.include_router(analysis_router, prefix=API_PREFIX)
    app.include_router(reports_router, prefix=API_PREFIX)
    app.include_router(history_router, prefix=API_PREFIX)
    return app
