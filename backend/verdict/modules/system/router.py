"""Служебные проверки. Без префикса /api/v1 и без входа: их дёргают Docker,
балансировщик и мониторинг клиента."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.db import get_session
from verdict.modules.system import service
from verdict.modules.system.schemas import Health, Readiness

router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> Health:
    """Процесс жив. Не ходит в базу: иначе сбой базы перезапускает api по кругу."""
    return Health()


@router.get("/ready", responses={503: {"model": Readiness}})
async def ready(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Readiness:
    """Готов принимать запросы: база доступна, миграции применены, очередь на месте."""
    result = await service.readiness(session, request.app.state.queue)
    if result.status != "ready":
        response.status_code = 503
    return result
