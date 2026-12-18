"""Доступ к таблицам подключений. Любой запрос — с фильтром по company_id."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.warehouse.models import (
    Connection,
    ConnectionCheckRun,
    QueryLimit,
    QueryRun,
    QuerySource,
    QueryStatus,
    VisibleTable,
)


async def get_connection(
    session: AsyncSession, *, company_id: uuid.UUID, connection_id: uuid.UUID
) -> Connection | None:
    stmt = select(Connection).where(
        Connection.id == connection_id, Connection.company_id == company_id
    )
    return await session.scalar(stmt)


async def list_connections(session: AsyncSession, company_id: uuid.UUID) -> list[Connection]:
    stmt = (
        select(Connection)
        .where(Connection.company_id == company_id)
        .order_by(func.lower(Connection.name))
    )
    return list((await session.scalars(stmt)).all())


async def name_taken(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    name: str,
    exclude: uuid.UUID | None = None,
) -> bool:
    stmt = select(Connection.id).where(
        Connection.company_id == company_id, func.lower(Connection.name) == name.lower()
    )
    if exclude is not None:
        stmt = stmt.where(Connection.id != exclude)
    return (await session.scalar(stmt)) is not None


async def list_visible_tables(
    session: AsyncSession, *, company_id: uuid.UUID, connection_id: uuid.UUID
) -> list[VisibleTable]:
    stmt = (
        select(VisibleTable)
        .where(VisibleTable.connection_id == connection_id, VisibleTable.company_id == company_id)
        .order_by(VisibleTable.schema_name, VisibleTable.table_name)
    )
    return list((await session.scalars(stmt)).all())


async def replace_visible_tables(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    connection_id: uuid.UUID,
    rows: Sequence[VisibleTable],
) -> None:
    """Список видимых таблиц приходит целиком — как состав команды в org."""
    await session.execute(
        delete(VisibleTable).where(
            VisibleTable.connection_id == connection_id, VisibleTable.company_id == company_id
        )
    )
    session.add_all(rows)
    await session.flush()


async def get_limits(session: AsyncSession, company_id: uuid.UUID) -> QueryLimit | None:
    return await session.get(QueryLimit, company_id)


async def get_run(
    session: AsyncSession, *, company_id: uuid.UUID, run_id: uuid.UUID
) -> QueryRun | None:
    stmt = select(QueryRun).where(QueryRun.id == run_id, QueryRun.company_id == company_id)
    return await session.scalar(stmt)


async def get_run_any_company(session: AsyncSession, *, run_id: uuid.UUID) -> QueryRun | None:
    """Для воркера: компанию он узнаёт из самой записи, а не из запроса.

    Дальше всё снова идёт с фильтром по `company_id` — подключение и лимиты
    берутся по компании этой записи.
    """
    return await session.get(QueryRun, run_id)


async def list_runs(
    session: AsyncSession, *, company_id: uuid.UUID, limit: int = 50
) -> list[QueryRun]:
    stmt = (
        select(QueryRun)
        .where(QueryRun.company_id == company_id)
        .order_by(QueryRun.created_at.desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def get_check(
    session: AsyncSession, *, company_id: uuid.UUID, check_id: uuid.UUID
) -> ConnectionCheckRun | None:
    stmt = select(ConnectionCheckRun).where(
        ConnectionCheckRun.id == check_id, ConnectionCheckRun.company_id == company_id
    )
    return await session.scalar(stmt)


async def get_check_any_company(
    session: AsyncSession, *, check_id: uuid.UUID
) -> ConnectionCheckRun | None:
    """Для воркера: компанию он берёт из самой записи."""
    return await session.get(ConnectionCheckRun, check_id)


async def count_visible_tables(
    session: AsyncSession, *, company_id: uuid.UUID
) -> dict[uuid.UUID, int]:
    """Сколько таблиц видно у каждого подключения — для списка на S3 одним запросом."""
    stmt = (
        select(VisibleTable.connection_id, func.count())
        .where(VisibleTable.company_id == company_id)
        .group_by(VisibleTable.connection_id)
    )
    return {row[0]: row[1] for row in (await session.execute(stmt)).all()}


async def object_runs(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    source: QuerySource,
    limit: int,
) -> list[QueryRun]:
    """Запросы объекта из одного источника в любом состоянии, сверху последний."""
    stmt = (
        select(QueryRun)
        .where(
            QueryRun.company_id == company_id,
            QueryRun.object_type == object_type,
            QueryRun.object_id == object_id,
            QueryRun.source == source,
        )
        .order_by(QueryRun.created_at.desc(), QueryRun.id.desc())
        .limit(limit)
    )
    return list(await session.scalars(stmt))


async def done_runs(
    session: AsyncSession, *, company_id: uuid.UUID, object_type: str, object_id: uuid.UUID
) -> list[QueryRun]:
    """Выполненные запросы объекта, сверху последний."""
    stmt = (
        select(QueryRun)
        .where(
            QueryRun.company_id == company_id,
            QueryRun.object_type == object_type,
            QueryRun.object_id == object_id,
            QueryRun.status == QueryStatus.DONE,
        )
        .order_by(QueryRun.created_at.desc())
    )
    return list((await session.scalars(stmt)).all())


async def last_successful_run(
    session: AsyncSession, *, company_id: uuid.UUID, object_type: str, object_id: uuid.UUID
) -> QueryRun | None:
    """Последняя удачная проверка объекта каталога (раздел 14, правило 15.2)."""
    stmt = (
        select(QueryRun)
        .where(
            QueryRun.company_id == company_id,
            QueryRun.object_type == object_type,
            QueryRun.object_id == object_id,
            QueryRun.status == QueryStatus.DONE,
        )
        .order_by(QueryRun.created_at.desc())
        .limit(1)
    )
    return await session.scalar(stmt)
