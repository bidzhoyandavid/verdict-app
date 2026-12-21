"""API подключений к хранилищу: /api/v1/warehouse/* (S3).

Компания берётся из сессии, никогда из запроса. Права — зависимостью
`requires(...)` из матрицы раздела 16. В хранилище клиента api не ходит:
«Тест подключения» ставит задачу воркеру, экран ждёт её результата.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from verdict.modules.auth.deps import AppSettings, DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.org.deps import requires
from verdict.modules.org.permissions import Permission
from verdict.modules.warehouse import repo, service
from verdict.modules.warehouse.models import Connection, ConnectionCheckRun, QueryLimit
from verdict.modules.warehouse.schemas import (
    CheckOut,
    CheckReportOut,
    ConnectionIn,
    ConnectionOut,
    ConnectionSaveIn,
    ConnectionsOut,
    LimitsIn,
    LimitsOut,
    VisibleTableIn,
    VisibleTablesIn,
    VisibleTablesOut,
)
from verdict.modules.warehouse.service import ConnectionDraft, TableChoice

router = APIRouter(prefix="/warehouse", tags=["warehouse"])

# Подключения заводит и правит владелец или аналитик (раздел 16).
ManageConnections = Annotated[Principal, Depends(requires(Permission.MANAGE_CONNECTIONS))]
# Смотреть список может всякий, кто видит настройки компании.
ViewConnections = Annotated[Principal, Depends(requires(Permission.VIEW_COMPANY_SETTINGS))]


def _check_out(check: ConnectionCheckRun) -> CheckOut:
    return CheckOut(
        id=check.id,
        status=check.status,
        driver=check.driver,
        report=CheckReportOut.model_validate(check.report or {}),
        created_at=check.created_at,
        finished_at=check.finished_at,
    )


def _connection_out(connection: Connection, visible_tables: int) -> ConnectionOut:
    return ConnectionOut(
        id=connection.id,
        name=connection.name,
        driver=connection.driver,
        host=connection.host,
        port=connection.port,
        database=connection.database,
        username=connection.username,
        status=connection.status,
        options={key: str(value) for key, value in (connection.options or {}).items()},
        tested_at=connection.tested_at,
        test_ok=connection.test_ok,
        # В отчёте — и каталог таблиц: по нему выбирают видимые таблицы.
        test_report=CheckReportOut.model_validate(connection.test_report or {}),
        visible_tables=visible_tables,
        created_at=connection.created_at,
    )


def _limits_out(limits: QueryLimit) -> LimitsOut:
    return LimitsOut(
        timeout_seconds=limits.timeout_seconds,
        max_result_rows=limits.max_result_rows,
        max_scanned_rows=limits.max_scanned_rows,
        max_scanned_bytes=limits.max_scanned_bytes,
        max_check_bytes=limits.max_check_bytes,
        max_analysis_rows=limits.max_analysis_rows,
    )


def _draft(payload: ConnectionIn, name: str = "") -> ConnectionDraft:
    return ConnectionDraft(
        name=name,
        driver=payload.driver,
        host=payload.host,
        port=payload.port,
        database=payload.database,
        username=payload.username,
        options=dict(payload.options),
    )


@router.get("/connections", response_model=ConnectionsOut)
async def list_connections(session: DbSession, principal: ViewConnections) -> ConnectionsOut:
    connections = await service.list_connections(session, company_id=principal.user.company_id)
    counts = await repo.count_visible_tables(session, company_id=principal.user.company_id)
    return ConnectionsOut(
        connections=[
            _connection_out(connection, counts.get(connection.id, 0)) for connection in connections
        ]
    )


@router.get("/connections/{connection_id}", response_model=ConnectionOut)
async def get_connection(
    connection_id: uuid.UUID, session: DbSession, principal: ViewConnections
) -> ConnectionOut:
    connection = await service.get_connection(
        session, company_id=principal.user.company_id, connection_id=connection_id
    )
    tables = await service.visible_tables(
        session, company_id=principal.user.company_id, connection_id=connection_id
    )
    return _connection_out(connection, len(tables))


@router.post("/checks", response_model=CheckOut, status_code=status.HTTP_202_ACCEPTED)
async def start_check(
    payload: ConnectionIn,
    session: DbSession,
    principal: ManageConnections,
    settings: AppSettings,
    connection_id: uuid.UUID | None = None,
) -> CheckOut:
    """«Тест подключения»: задача воркеру. Ответ — 202 и id, результат — по GET."""
    check = await service.start_check(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        draft=_draft(payload),
        secret=payload.secret,
        settings=settings,
        connection_id=connection_id,
    )
    await session.commit()
    await service.check_later(check)
    return _check_out(check)


@router.get("/checks/{check_id}", response_model=CheckOut)
async def get_check(
    check_id: uuid.UUID, session: DbSession, principal: ManageConnections
) -> CheckOut:
    check = await service.get_check(
        session, company_id=principal.user.company_id, check_id=check_id
    )
    return _check_out(check)


@router.post("/connections", response_model=ConnectionOut, status_code=status.HTTP_201_CREATED)
async def create_connection(
    payload: ConnectionSaveIn,
    session: DbSession,
    principal: ManageConnections,
    settings: AppSettings,
) -> ConnectionOut:
    """Сохранить подключение по успешному тесту (правило 15.2)."""
    check = await service.get_check(
        session, company_id=principal.user.company_id, check_id=payload.check_id
    )
    connection = await service.create_connection(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        draft=service.draft_of(check, name=payload.name),
        secret=service.secret_of(check, settings),
        check=service.check_of(check),
        settings=settings,
    )
    await session.commit()
    return _connection_out(connection, 0)


@router.patch("/connections/{connection_id}", response_model=ConnectionOut)
async def update_connection(
    connection_id: uuid.UUID,
    payload: ConnectionSaveIn,
    session: DbSession,
    principal: ManageConnections,
    settings: AppSettings,
) -> ConnectionOut:
    check = await service.get_check(
        session, company_id=principal.user.company_id, check_id=payload.check_id
    )
    connection = await service.update_connection(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        connection_id=connection_id,
        draft=service.draft_of(check, name=payload.name),
        secret=service.secret_of(check, settings),
        check=service.check_of(check),
        settings=settings,
    )
    tables = await service.visible_tables(
        session, company_id=principal.user.company_id, connection_id=connection_id
    )
    await session.commit()
    return _connection_out(connection, len(tables))


@router.post("/connections/{connection_id}/revoke", response_model=ConnectionOut)
async def revoke_connection(
    connection_id: uuid.UUID,
    session: DbSession,
    principal: ManageConnections,
) -> ConnectionOut:
    """Отозвать доступ: секрет стирается, запросы по подключению больше не идут."""
    connection = await service.revoke_connection(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        connection_id=connection_id,
    )
    await session.commit()
    return _connection_out(connection, 0)


@router.get("/connections/{connection_id}/tables", response_model=VisibleTablesOut)
async def visible_tables(
    connection_id: uuid.UUID, session: DbSession, principal: ViewConnections
) -> VisibleTablesOut:
    rows = await service.visible_tables(
        session, company_id=principal.user.company_id, connection_id=connection_id
    )
    return VisibleTablesOut(
        tables=[
            VisibleTableIn(
                schema_name=row.schema_name,
                table=row.table_name,
                excluded_columns=list(row.excluded_columns or []),
            )
            for row in rows
        ]
    )


@router.put("/connections/{connection_id}/tables", response_model=VisibleTablesOut)
async def set_visible_tables(
    connection_id: uuid.UUID,
    payload: VisibleTablesIn,
    session: DbSession,
    principal: ManageConnections,
) -> VisibleTablesOut:
    rows = await service.set_visible_tables(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        connection_id=connection_id,
        tables=[
            TableChoice(table.schema_name, table.table, tuple(table.excluded_columns))
            for table in payload.tables
        ],
    )
    await session.commit()
    return VisibleTablesOut(
        tables=[
            VisibleTableIn(
                schema_name=row.schema_name,
                table=row.table_name,
                excluded_columns=list(row.excluded_columns or []),
            )
            for row in rows
        ]
    )


@router.get("/limits", response_model=LimitsOut)
async def get_limits(session: DbSession, principal: ViewConnections) -> LimitsOut:
    limits = await service.limits(session, principal.user.company_id)
    await session.commit()
    return _limits_out(limits)


@router.put("/limits", response_model=LimitsOut)
async def set_limits(
    payload: LimitsIn, session: DbSession, principal: ManageConnections
) -> LimitsOut:
    limits = await service.set_limits(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        timeout_seconds=payload.timeout_seconds,
        max_result_rows=payload.max_result_rows,
        max_scanned_rows=payload.max_scanned_rows,
        max_scanned_bytes=payload.max_scanned_bytes,
        max_check_bytes=payload.max_check_bytes,
        max_analysis_rows=payload.max_analysis_rows,
    )
    await session.commit()
    return _limits_out(limits)
