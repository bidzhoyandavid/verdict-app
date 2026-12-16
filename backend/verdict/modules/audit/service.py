"""Публичный интерфейс журнала для других модулей."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.audit import repo
from verdict.modules.audit.models import AuditLog


def record(
    session: AsyncSession,
    *,
    action: str,
    object_type: str,
    object_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """Добавить запись в текущую транзакцию.

    Commit не делает намеренно: запись и изменение коммитит вызывающий одним
    commit — откат изменения откатывает и запись (tech-spec 6).
    В details — что изменилось, но не строки данных и не секреты.
    """
    entry = AuditLog(
        company_id=company_id,
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        details=details or {},
    )
    repo.add(session, entry)
    return entry


async def history(
    session: AsyncSession, *, company_id: uuid.UUID | None, object_type: str, object_id: uuid.UUID
) -> list[AuditLog]:
    return await repo.list_for_object(
        session, company_id=company_id, object_type=object_type, object_id=object_id
    )
