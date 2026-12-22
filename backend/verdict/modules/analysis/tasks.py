"""Задачи анализа: прогон по плану в воркере (этап 7)."""

from __future__ import annotations

import uuid

import structlog

from verdict.config import get_settings
from verdict.modules.analysis import worker
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant import tasks as assistant_tasks
from verdict.modules.notify import service as notify
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)


# Без повторов: прогон ходит в хранилище клиента, а повтор — это его время и деньги.
@app.task(name="analysis.run", queue="warehouse")
async def run_analysis(analysis_run_id: str) -> str:
    async with worker_sessions()() as session:
        run = await worker.execute(
            session, run_id=uuid.UUID(analysis_run_id), settings=get_settings()
        )
        await session.commit()
        # Письмо «нужна проверка вывода» записано в той же транзакции — теперь отправить.
        await notify.deliver_queued(session)
        # Конвейер задал вопросы по данным: агент предупреждает человека в чате.
        step = await assistant.analysis_findings(session, run=run)
        await session.commit()
    if step is not None:
        await assistant_tasks.step_later(
            company_id=step.company_id,
            test_id=step.test_id,
            actor_id=step.actor_id,
            locale=step.locale,
        )
    log.info("analysis_run_finished", analysis_run_id=analysis_run_id, status=run.status)
    return str(run.status)


async def run_later(analysis_run_id: uuid.UUID) -> None:
    """В очередь — только после commit: иначе воркер не найдёт прогон."""
    await run_analysis.defer_async(analysis_run_id=str(analysis_run_id))
