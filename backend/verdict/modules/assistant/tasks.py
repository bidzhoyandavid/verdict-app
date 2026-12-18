"""Задача шага агента (tech-spec 5.1): к модели ходит только воркер.

Повторов нет намеренно, как у запросов к витрине: вызов модели стоит денег, а
незавершённый шаг виден в переписке — человек напишет снова сам. Отказ модели
цикл уже записал сообщением, поэтому задача просто заканчивается.
"""

from __future__ import annotations

import uuid

import structlog

from verdict.config import get_settings
from verdict.modules.assistant import service
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)


@app.task(name="assistant.step", queue="llm")
async def step(
    company_id: str, test_id: str, actor_id: str | None = None, locale: str = "ru"
) -> str:
    sessions = worker_sessions()
    async with sessions() as session:
        result = await service.advance(
            session,
            sessions,
            request=service.StepRequest(
                company_id=uuid.UUID(company_id),
                test_id=uuid.UUID(test_id),
                actor_id=uuid.UUID(actor_id) if actor_id else None,
                locale=locale,
            ),
            settings=get_settings(),
        )
        await session.commit()
    log.info("assistant_step_finished", test_id=test_id, outcome=result.outcome)
    return str(result.outcome)


async def step_later(
    *, company_id: uuid.UUID, test_id: uuid.UUID, actor_id: uuid.UUID | None, locale: str = "ru"
) -> None:
    """Поставить шаг в очередь. Только после commit: иначе воркер не увидит сообщение."""
    await step.defer_async(
        company_id=str(company_id),
        test_id=str(test_id),
        actor_id=str(actor_id) if actor_id else None,
        locale=locale,
    )
