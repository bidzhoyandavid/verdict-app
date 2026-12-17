"""Задача выполнения запроса к хранилищу клиента (tech-spec 4).

В хранилище ходит только воркер: api оценивает запрос и ставит задачу.
Повторов нет намеренно — запрос к хранилищу стоит времени и денег, а
«само повторится» превращает один дорогой запрос в несколько.
"""

from __future__ import annotations

import uuid

import structlog

from verdict.config import get_settings
from verdict.modules.warehouse import runner, service
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)


@app.task(name="warehouse.run_query", queue="warehouse")
async def run_query(query_run_id: str) -> str:
    async with worker_sessions()() as session:
        executed = await runner.execute(
            session, run_id=uuid.UUID(query_run_id), settings=get_settings()
        )
        await session.commit()
    # В журнал приложения — только метки: ни SQL, ни строк ответа.
    log.info(
        "query_run_finished",
        query_run_id=query_run_id,
        status=executed.run.status,
        rows=executed.run.result_rows,
        elapsed_ms=executed.run.elapsed_ms,
    )
    return str(executed.run.status)


@app.task(name="warehouse.test_connection", queue="warehouse")
async def test_connection(check_id: str) -> str:
    """«Тест подключения» с экрана S3: соединение, права, каталог таблиц."""
    async with worker_sessions()() as session:
        check = await service.run_check(
            session, check_id=uuid.UUID(check_id), settings=get_settings()
        )
        status = str(check.status)
        await session.commit()
    log.info("connection_check_finished", check_id=check_id, status=status)
    return status
