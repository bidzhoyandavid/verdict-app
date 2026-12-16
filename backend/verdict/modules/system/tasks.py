from __future__ import annotations

import structlog

from verdict.worker import app

log = structlog.get_logger(__name__)


@app.task(name="system.ping", queue="system")
async def ping() -> str:
    """Проверка цепочки api → очередь → worker (smoke-тест, tech-spec 14.2)."""
    log.info("system_ping")
    return "pong"
