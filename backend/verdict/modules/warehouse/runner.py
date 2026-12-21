"""Исполнитель запросов: один путь для всех (tech-spec 4, правило 15.1).

Любой запрос к хранилищу клиента — из ассистента, каталога метрик или анализа —
проходит один и тот же порядок:

0. шаблон (`template.py`) — подстановка `{start}`, `{end}`, `{experiment}`,
   `{exposure}`: значения уходят параметрами драйвера, таблица назначений —
   идентификатором, неизвестный параметр отклоняется до соединения с базой;
1. `sqlguard` — только чтение и только видимые таблицы, до соединения с базой;
2. оценка до выполнения (`EXPLAIN`, `EXPLAIN ESTIMATE`, dry run);
3. сравнение с лимитами компании: выше — запрос ждёт человека с правом;
4. выполнение в воркере, результат обрезается по лимиту строк;
5. запись в `QueryRun` на каждом шаге, включая отказ.

Шаги 1–3 делает api (быстро и без соединения с хранилищем в случае отказа),
шаг 4 — только воркер: api наружу не ходит.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import AppError, ConflictError, NotFoundError, register_messages
from verdict.modules.audit import service as audit
from verdict.modules.warehouse import repo, service
from verdict.modules.warehouse.adapters import QueryResult, WarehouseError
from verdict.modules.warehouse.models import (
    Connection,
    Driver,
    QueryLimit,
    QueryRun,
    QuerySource,
    QueryStatus,
)
from verdict.modules.warehouse.sqlguard import SqlGuardError, VisibleTable, check
from verdict.modules.warehouse.template import TemplateError, decode, encode, render

register_messages(
    {
        "query_needs_confirmation": {
            "ru": "Запрос выше лимита компании: нужно подтверждение.",
            "en": "The query is above the company limit: confirmation is required.",
        },
        "query_not_pending": {
            "ru": "Этот запрос уже выполнен или отклонён.",
            "en": "This query has already run or been refused.",
        },
        "query_not_confirmed": {
            "ru": "Запрос ждёт подтверждения человека с правом.",
            "en": "The query is waiting for confirmation.",
        },
        "no_visible_tables": {
            "ru": "В подключении не выбраны видимые таблицы.",
            "en": "No tables are marked visible for this connection.",
        },
    }
)


class QueryRefused(AppError):
    status_code = 422


@dataclass(frozen=True, slots=True)
class Executed:
    """Итог выполнения: запись журнала и сам ответ хранилища.

    Ответ живёт только в памяти вызывающего — в журнал уходит число строк и
    время, но не данные (ТЗ 9).
    """

    run: QueryRun
    result: QueryResult | None


@dataclass(frozen=True, slots=True)
class Verdict:
    """Что делать с запросом после оценки."""

    run: QueryRun
    needs_confirmation: bool

    @property
    def may_run(self) -> bool:
        return not self.needs_confirmation


def default_schema(connection: Connection) -> str:
    """Схему по умолчанию знает `service`: это свойство подключения, не запроса."""
    return service.default_schema_of(connection)


def over_limit(
    *, rows: int | None, scanned_bytes: int | None, limits: QueryLimit
) -> tuple[bool, dict[str, int]]:
    """Выше ли оценка лимита компании (правило 15.1).

    Сравниваются прочитанные строки и прочитанные байты — то, за что платят
    временем и деньгами. Лимит на строки ответа здесь ни при чём: ответ
    обрезается при выполнении, а не запрещает запрос.
    """
    exceeded: dict[str, int] = {}
    if rows is not None and rows > limits.max_scanned_rows:
        exceeded["scanned_rows"] = rows
    if scanned_bytes is not None and scanned_bytes > limits.max_scanned_bytes:
        exceeded["scanned_bytes"] = scanned_bytes
    return bool(exceeded), exceeded


async def plan(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    connection_id: uuid.UUID,
    sql: str,
    source: QuerySource,
    settings: Settings,
    values: Mapping[str, Any] | None = None,
    object_type: str = "",
    object_id: uuid.UUID | None = None,
    wrap: Callable[[Driver], Callable[[str], str]] | None = None,
) -> Verdict:
    """Проверить, оценить и решить: выполнять или ждать человека.

    `values` — значения шаблона: границы периода, идентификатор теста, таблица
    назначений. Без них шаблонный SQL до хранилища не доходит.

    `object_type` и `object_id` — что проверяли (раздел 14): версия метрики,
    версия примера, позже — тест. По этой ссылке каталог узнаёт, была ли у
    версии удачная проверка, прежде чем дать отметить её проверенной.

    Отклонённый разбором запрос тоже попадает в журнал — иначе видно только то,
    что выполнилось. Commit — за вызывающим.

    `wrap` — обёртка по драйверу подключения (агрегаты SQL метрики): выполняется
    обёрнутый текст, а в `sql_template` остаётся написанный человеком — его
    правят и сохраняют в библиотеку, а не обёртку.
    """
    connection = await service.get_connection(
        session, company_id=company_id, connection_id=connection_id
    )
    limits = await service.limits(session, company_id)
    visible = await repo.list_visible_tables(
        session, company_id=company_id, connection_id=connection_id
    )

    run = QueryRun(
        company_id=company_id,
        connection_id=connection.id,
        source=source,
        status=QueryStatus.REFUSED,
        sql=sql.strip(),
        sql_template=sql.strip(),
        actor_id=actor_id,
        object_type=object_type,
        object_id=object_id,
    )

    if not visible:
        return _refuse(session, run, code="no_visible_tables")
    if wrap is not None:
        sql = wrap(Driver(connection.driver))(sql)
        run.sql = sql.strip()
    try:
        rendered = render(
            sql,
            driver=Driver(connection.driver),
            values=values or {},
            default_schema=default_schema(connection),
        )
    except TemplateError as error:
        return _refuse(session, run, code=error.code, detail=str(error.details))
    run.params = encode(rendered.params)

    try:
        # Разбирается текст с литералами: `%(start)s` не разберёт ни один
        # диалект, а таблицы, колонки и функции от способа передачи значения
        # не зависят.
        checked = check(
            rendered.sql_for_guard,
            driver=Driver(connection.driver),
            visible=[
                VisibleTable.of(row.schema_name, row.table_name, row.excluded_columns)
                for row in visible
            ],
            default_schema=default_schema(connection),
        )
    except SqlGuardError as error:
        return _refuse(session, run, code=error.code, detail=str(error.details))

    # В журнал и в хранилище уходит текст с местозаполнителями драйвера:
    # значения в нём не склеены, а связываются при выполнении.
    run.sql = rendered.sql.strip().rstrip(";").strip() if rendered.params else checked.sql
    adapter = service.adapter_for_connection(connection, settings)
    try:
        estimate = await adapter.estimate(
            run.sql, service.limits_for(limits), rendered.params or None
        )
    except WarehouseError as error:
        return _refuse(session, run, code=error.code, detail=str(error.details))

    exceeded, details = over_limit(
        rows=estimate.rows, scanned_bytes=estimate.bytes_scanned, limits=limits
    )
    run.estimate_rows = estimate.rows
    run.estimate_bytes = estimate.bytes_scanned
    run.estimate_cost = estimate.cost
    run.estimate_details = {**estimate.details, "exceeded": details}
    run.over_limit = exceeded
    run.status = QueryStatus.NEEDS_CONFIRMATION if exceeded else QueryStatus.ESTIMATED
    run.error_code = ""
    session.add(run)
    await session.flush()

    if exceeded:
        # Решение человека — событие для журнала компании, а не только для таблицы.
        audit.record(
            session,
            action="warehouse.query.needs_confirmation",
            object_type="query_run",
            object_id=run.id,
            company_id=company_id,
            actor_id=actor_id,
            details={"exceeded": details, "source": source.value},
        )
    return Verdict(run=run, needs_confirmation=exceeded)


def _refuse(session: AsyncSession, run: QueryRun, *, code: str, detail: str = "") -> Verdict:
    run.status = QueryStatus.REFUSED
    run.error_code = code
    run.error_detail = detail
    run.finished_at = datetime.now(UTC)
    session.add(run)
    return Verdict(run=run, needs_confirmation=False)


async def confirm(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    confirmed_by: uuid.UUID,
    run_id: uuid.UUID,
) -> QueryRun:
    """Подтверждение дорогого запроса человеком с правом (правило 15.1).

    Право проверяет вызывающий (`requires(Permission.CONFIRM_QUERY_COST)`):
    сервис не сравнивает роли руками.
    """
    run = await get_run(session, company_id=company_id, run_id=run_id)
    if run.status != QueryStatus.NEEDS_CONFIRMATION:
        raise ConflictError("query_not_pending")
    run.status = QueryStatus.CONFIRMED
    run.confirmed_by = confirmed_by
    run.confirmed_at = datetime.now(UTC)
    await session.flush()

    audit.record(
        session,
        action="warehouse.query.confirmed",
        object_type="query_run",
        object_id=run.id,
        company_id=company_id,
        actor_id=confirmed_by,
        details={"estimate_rows": run.estimate_rows, "estimate_bytes": run.estimate_bytes},
    )
    return run


async def refuse(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    run_id: uuid.UUID,
) -> QueryRun:
    """Человек отказался платить за запрос: он остаётся в журнале отклонённым."""
    run = await get_run(session, company_id=company_id, run_id=run_id)
    if run.status != QueryStatus.NEEDS_CONFIRMATION:
        raise ConflictError("query_not_pending")
    _refuse(session, run, code="refused_by_human")
    audit.record(
        session,
        action="warehouse.query.refused",
        object_type="query_run",
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"estimate_rows": run.estimate_rows, "estimate_bytes": run.estimate_bytes},
    )
    await session.flush()
    return run


async def get_run(session: AsyncSession, *, company_id: uuid.UUID, run_id: uuid.UUID) -> QueryRun:
    run = await repo.get_run(session, company_id=company_id, run_id=run_id)
    if run is None:
        raise NotFoundError()
    return run


async def execute(session: AsyncSession, *, run_id: uuid.UUID, settings: Settings) -> Executed:
    """Выполнить запрос и записать факт. Только воркер (tech-spec 4).

    Запрос, который ждёт подтверждения, не выполняется: до хранилища он не
    доходит, даже если задача поставлена.
    """
    run = await repo.get_run_any_company(session, run_id=run_id)
    if run is None:
        raise NotFoundError()
    if run.status not in {QueryStatus.ESTIMATED, QueryStatus.CONFIRMED}:
        raise ConflictError("query_not_confirmed")
    if run.connection_id is None:
        raise ConflictError("connection_revoked")

    connection = await service.get_connection(
        session, company_id=run.company_id, connection_id=run.connection_id
    )
    limits = await service.limits(session, run.company_id)
    run.status = QueryStatus.RUNNING
    await session.flush()

    adapter = service.adapter_for_connection(connection, settings)
    try:
        params = decode(run.params)
    except TemplateError as error:
        run.status = QueryStatus.FAILED
        run.error_code = error.code
        run.error_detail = str(error.details)
        run.finished_at = datetime.now(UTC)
        await session.flush()
        return Executed(run=run, result=None)

    try:
        result = await adapter.execute(
            run.sql,
            service.limits_for(limits, analysis=run.source == QuerySource.ANALYSIS),
            params or None,
        )
    except WarehouseError as error:
        run.status = QueryStatus.FAILED
        run.error_code = error.code
        run.error_detail = str(error.details)
        run.finished_at = datetime.now(UTC)
        await session.flush()
        return Executed(run=run, result=None)

    run.status = QueryStatus.DONE
    run.result_rows = len(result.rows)
    run.result_truncated = result.truncated
    run.elapsed_ms = int(result.elapsed_seconds * 1000)
    run.result_shape = shape_of(result)
    run.finished_at = datetime.now(UTC)
    await session.flush()
    return Executed(run=run, result=result)


def shape_of(result: QueryResult) -> dict[str, Any]:
    """Структура ответа: имена колонок и типы значений, без самих значений.

    Тип берётся из первой строки — хранилища отдают его по-разному, а экрану
    и ассистенту нужно одно: что это, число или текст (ТЗ 9).
    """
    first = result.rows[0] if result.rows else ()
    return {
        "columns": [
            {
                "name": name,
                "type": type(first[index]).__name__ if index < len(first) else "unknown",
            }
            for index, name in enumerate(result.columns)
        ],
        "rows": len(result.rows),
        "truncated": result.truncated,
    }
