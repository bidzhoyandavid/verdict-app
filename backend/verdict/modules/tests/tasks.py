"""Задачи модуля тестов: базовые значения, напоминания и перевод по дате."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import structlog

from verdict.config import get_settings
from verdict.modules.notify import service as notify
from verdict.modules.tests import assignments, baseline, launch, letters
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


@app.task(name="tests.run_assignment_check", queue="warehouse")
async def run_assignment_check(query_run_id: str) -> str:
    async with worker_sessions()() as session:
        status = await assignments.finish(
            session, run_id=uuid.UUID(query_run_id), settings=get_settings()
        )
        await session.commit()
    log.info("assignment_check_finished", query_run_id=query_run_id, status=status)
    return str(status)


async def assignment_check_later(query_run_id: uuid.UUID) -> None:
    """В очередь — только после commit, как и запрос базовых значений."""
    await run_assignment_check.defer_async(query_run_id=str(query_run_id))


# Раз в час: срок наступает в то же время суток, когда тест отправили, и письмо
# приходит в пределах часа от него.
@app.periodic(cron="7 * * * *")
@app.task(name="tests.remind_reviews", queue="mail")
async def remind_reviews(timestamp: int | None = None) -> int:
    """Напоминает о тестах, которые 2 рабочих дня никто не взял (правило 15.4)."""
    async with worker_sessions()() as session:
        reminded = await letters.remind_overdue(session, now=datetime.now(UTC))
        await session.commit()
        await notify.deliver_queued(session)
    if reminded:
        log.info("design_reviews_reminded", count=reminded)
    return reminded


# Сутки у каждой компании начинаются в свой час, а пояса бывают со сдвигом на
# 15 и 30 минут: четверть часа — самый грубый шаг, который попадает во все.
@app.periodic(cron="*/15 * * * *")
@app.task(name="tests.finish_due", queue="mail")
async def finish_due(timestamp: int | None = None) -> int:
    """Переводит в «Пора анализировать» тесты, чья дата остановки наступила (L2)."""
    async with worker_sessions()() as session:
        finished = len(await launch.finish_due(session, now=datetime.now(UTC)))
        await session.commit()
        await notify.deliver_queued(session)
    if finished:
        log.info("tests_finished", count=finished)
    return finished
