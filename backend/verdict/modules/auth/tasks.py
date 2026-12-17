"""Периодическая уборка таблиц входа (tech-spec 7).

Почему воркер, а не api: чистка — долгая запись, а api обслуживает запрос.
"""

from __future__ import annotations

import structlog

from verdict.modules.auth import service
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)


# Каждый час: сессии истекают круглые сутки, а чистка дешёвая — по индексу
# expires_at. timestamp передаёт procrastinate периодическим задачам.
@app.periodic(cron="17 * * * *")
@app.task(name="auth.purge_stale", queue="maintenance")
async def purge_stale(timestamp: int | None = None) -> None:
    """Удаляет попытки входа старше суток и сессии с истёкшим сроком."""
    async with worker_sessions()() as session:
        attempts, sessions = await service.purge_stale(session)
    log.info("auth_purged", login_attempts=attempts, auth_sessions=sessions)
