"""Задачи модуля тестов: запрос базовых значений и напоминание о проверке (этап 5)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import structlog

from verdict.config import get_settings
from verdict.modules.notify import service as notify
from verdict.modules.tests import baseline, letters
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)


# Повторов нет намеренно, как у остальных запросов к витрине: они стоят времени и
# денег клиента.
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


# Раз в час: срок наступает в то же время суток, когда тест отправили, и письмо
# приходит в пределах часа от него.
@app.periodic(cron="7 * * * *")
@app.task(name="tests.remind_reviews", queue="mail")
async def remind_reviews(timestamp: int | None = None) -> int:
    """Напоминает о тестах, которые 2 рабочих дня никто не взял (правило 15.4)."""
    zone = ZoneInfo(get_settings().business_timezone)
    async with worker_sessions()() as session:
        reminded = await letters.remind_overdue(session, zone=zone, now=datetime.now(UTC))
        await session.commit()
        await notify.deliver_queued(session)
    if reminded:
        log.info("design_reviews_reminded", count=reminded)
    return reminded
