from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.audit.models import AuditLog


def add(session: AsyncSession, entry: AuditLog) -> None:
    session.add(entry)


async def list_for_object(
    session: AsyncSession, *, company_id: uuid.UUID | None, object_type: str, object_id: uuid.UUID
) -> list[AuditLog]:
    # company_id в фильтре всегда, даже когда object_id уникален: изоляция
    # компаний не должна зависеть от того, угадал ли вызывающий чужой id.
    stmt = (
        select(AuditLog)
        .where(
            AuditLog.company_id.is_(None)
            if company_id is None
            else AuditLog.company_id == company_id,
            AuditLog.object_type == object_type,
            AuditLog.object_id == object_id,
        )
        .order_by(AuditLog.created_at, AuditLog.id)
    )
    return list((await session.scalars(stmt)).all())
