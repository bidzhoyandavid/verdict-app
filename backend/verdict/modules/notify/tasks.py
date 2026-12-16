"""Задачи почты: отправка письма и добор забытых (tech-spec 3.1).

Письма шлёт только воркер. Задача получает id строки `notification` — ни адреса,
ни токена в очереди нет.
"""

from __future__ import annotations

import uuid

import procrastinate
import structlog

from verdict.modules.notify import service
from verdict.worker import app, worker_sessions

log = structlog.get_logger(__name__)

# Почта падает временно — релей недоступен, лимит провайдера. Растущие паузы
# (~1 мин → ~16 мин) переживают короткую недоступность без потока попыток.
RETRY = procrastinate.RetryStrategy(max_attempts=service.MAX_ATTEMPTS, wait=60, exponential_wait=2)


@app.task(name="notify.send", queue="mail", retry=RETRY)
async def send_notification(notification_id: str) -> str:
    async with worker_sessions()() as session:
        status = await service.deliver(session, uuid.UUID(notification_id))
    return status.value


# Раз в пять минут: письмо, не попавшее в очередь из-за падения api, уходит
# с задержкой в минуты, а не остаётся в базе навсегда.
@app.periodic(cron="*/5 * * * *")
@app.task(name="notify.sweep", queue="mail")
async def sweep(timestamp: int | None = None) -> int:
    """Ставит в очередь письма, которые давно висят неотправленными."""
    async with worker_sessions()() as session:
        pending = await service.pending_to_resend(session)
    for notification_id in pending:
        await send_notification.defer_async(notification_id=str(notification_id))
    if pending:
        log.info("notifications_requeued", count=len(pending))
    return len(pending)
