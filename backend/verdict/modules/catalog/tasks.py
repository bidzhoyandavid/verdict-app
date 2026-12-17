"""Задача проверки SQL каталога на данных (этап 3, шаг 3).

Отдельная от `warehouse.run_query`, потому что после выполнения считаются
агрегаты метрики, а это знание каталога, не хранилища. Сам запрос выполняет
общий исполнитель: в хранилище клиента ходит только воркер.

Повторов нет намеренно, как и у `warehouse.run_query`: запрос к витрине стоит
времени и денег.
"""

from __future__ import annotations

import uuid

import structlog

from verdict.config import get_settings
from verdict.modules.catalog import check
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)


@app.task(name="catalog.run_check", queue="warehouse")
async def run_check(query_run_id: str) -> str:
    async with worker_sessions()() as session:
        status = await check.finish_check(
            session, run_id=uuid.UUID(query_run_id), settings=get_settings()
        )
        await session.commit()
    # В журнал приложения — только метки: ни SQL, ни строк, ни агрегатов.
    log.info("catalog_check_finished", query_run_id=query_run_id, status=status)
    return str(status)


async def check_later(query_run_id: uuid.UUID) -> None:
    """Поставить проверку в очередь. Только после commit: иначе воркер не найдёт строку."""
    await run_check.defer_async(query_run_id=str(query_run_id))
