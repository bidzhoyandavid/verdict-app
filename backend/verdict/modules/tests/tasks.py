"""Задача запроса базовых значений (этап 5, шаг 3).

Повторов нет намеренно, как у остальных запросов к витрине: они стоят времени
и денег клиента.
"""

from __future__ import annotations

import uuid

import structlog

from verdict.config import get_settings
from verdict.modules.tests import baseline
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)


@app.task(name="tests.run_baseline", queue="warehouse")
async def run_baseline(query_run_id: str) -> str:
    async with worker_sessions()() as session:
        status = await baseline.finish(
            session, run_id=uuid.UUID(query_run_id), settings=get_settings()
        )
        await session.commit()
    log.info("baseline_query_finished", query_run_id=query_run_id, status=status)
    return str(status)


async def baseline_later(query_run_id: uuid.UUID) -> None:
    """Поставить запрос в очередь. Только после commit: иначе воркер не найдёт строку."""
    await run_baseline.defer_async(query_run_id=str(query_run_id))
