from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.notify.models import Notification, NotificationStatus


async def get(session: AsyncSession, notification_id: uuid.UUID) -> Notification | None:
    return await session.get(Notification, notification_id)


async def stale_pending(
    session: AsyncSession, *, older_than: timedelta, limit: int
) -> list[uuid.UUID]:
    """Письма, которые висят неотправленными: api упал между commit и очередью."""
    stmt = (
        select(Notification.id)
        .where(
            Notification.status == NotificationStatus.PENDING,
            Notification.created_at < func.now() - older_than,
        )
        .order_by(Notification.created_at)
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())
