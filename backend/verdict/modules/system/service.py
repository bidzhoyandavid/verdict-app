"""Проверки готовности (tech-spec 14.2): база, миграции, очередь."""

from __future__ import annotations

from functools import lru_cache
from importlib.metadata import version
from pathlib import Path

import procrastinate
import structlog
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.system.schemas import Check, Readiness

log = structlog.get_logger(__name__)

ALEMBIC_INI = Path(__file__).resolve().parents[3] / "alembic.ini"


@lru_cache
def alembic_heads() -> frozenset[str]:
    # Голова миграций определяется кодом и за время жизни процесса не меняется.
    config = Config(str(ALEMBIC_INI))
    return frozenset(ScriptDirectory.from_config(config).get_heads())


def app_version() -> str:
    return version("verdict")


async def check_database(session: AsyncSession) -> Check:
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        log.warning("ready_database_failed", error=type(exc).__name__)
        return Check(ok=False, reason="database_unavailable")
    return Check(ok=True)


async def check_migrations(session: AsyncSession) -> Check:
    try:
        rows = await session.execute(text("SELECT version_num FROM alembic_version"))
        current = frozenset(row[0] for row in rows)
    except (SQLAlchemyError, OSError) as exc:
        log.warning("ready_migrations_failed", error=type(exc).__name__)
        await session.rollback()
        return Check(ok=False, reason="migrations_not_applied")
    if current != alembic_heads():
        return Check(ok=False, reason="migrations_behind")
    return Check(ok=True)


async def check_queue(queue: procrastinate.App) -> Check:
    try:
        exists = await queue.check_connection_async()
    except (procrastinate.exceptions.ConnectorException, OSError) as exc:
        log.warning("ready_queue_failed", error=type(exc).__name__)
        return Check(ok=False, reason="queue_unavailable")
    return Check(ok=True) if exists else Check(ok=False, reason="queue_schema_missing")


async def readiness(session: AsyncSession, queue: procrastinate.App) -> Readiness:
    checks = {
        "database": await check_database(session),
        "migrations": await check_migrations(session),
        "queue": await check_queue(queue),
    }
    status = "ready" if all(c.ok for c in checks.values()) else "not_ready"
    return Readiness(status=status, version=app_version(), checks=checks)
