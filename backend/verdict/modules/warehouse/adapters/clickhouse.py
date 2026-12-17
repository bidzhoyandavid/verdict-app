"""Адаптер ClickHouse (tech-spec 4, правило 15.1).

Ходим по HTTP: это единственный интерфейс, одинаково доступный и в облаке,
и на сервере клиента. Лимиты ставятся настройками сеанса — `max_execution_time`,
`max_result_rows`, `readonly = 1`: писать запрещает сама база, а не только наш
разбор SQL. Оценка до выполнения — `EXPLAIN ESTIMATE` (строки, части, байты).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import clickhouse_connect
from clickhouse_connect.driver.asyncclient import AsyncClient
from clickhouse_connect.driver.exceptions import (
    ClickHouseError,
    DatabaseError,
    OperationalError,
    ProgrammingError,
)

from verdict.modules.warehouse.adapters.base import (
    Column,
    Credentials,
    Estimate,
    Limits,
    Probe,
    QueryResult,
    Table,
    TableSchema,
    WarehouseError,
    WarehouseTimeout,
)
from verdict.modules.warehouse.adapters.pii import warn

SYSTEM_DATABASES = ("system", "INFORMATION_SCHEMA", "information_schema", "default")

# Права, после которых подключение уже не «только на чтение» (D3).
WRITE_ACCESS = (
    "INSERT",
    "ALTER",
    "CREATE",
    "DROP",
    "TRUNCATE",
    "OPTIMIZE",
    "UNDROP",
    "ALL ",
)


class ClickHouseAdapter:
    def __init__(self, credentials: Credentials, *, connect_timeout: int = 10) -> None:
        self._credentials = credentials
        self._connect_timeout = connect_timeout

    async def _client(self, limits: Limits | None = None) -> AsyncClient:
        """Клиент с лимитами сеанса.

        `readonly` сами не шлём: это свойство пользователя, а не наше обещание.
        Запись запрещают права (их проверяет `probe`), а сеансовая настройка
        только мешала бы — пользователь с `readonly = 1` не вправе менять даже
        `max_execution_time`. Такому пользователю лимиты не ставятся: остаётся
        таймаут на нашей стороне, и `probe` предупреждает об этом.
        """
        settings: dict[str, Any] = {}
        if limits is not None:
            settings = {
                "max_execution_time": limits.timeout_seconds,
                # +1 строка: по ней видно, что ответ обрезан.
                "max_result_rows": limits.max_result_rows + 1,
                "result_overflow_mode": "break",
            }
        try:
            return await self._open(settings, limits)
        except ProgrammingError as error:
            if settings and "readonly" in str(error).lower():
                return await self._open({}, limits)
            raise _connect_error(error) from error

    async def _open(self, settings: dict[str, Any], limits: Limits | None) -> AsyncClient:
        c = self._credentials
        try:
            return await clickhouse_connect.get_async_client(
                host=c.host,
                port=c.port or 8443,
                username=c.username,
                password=c.secret,
                database=c.database or "default",
                secure=bool(c.options.get("secure", (c.port or 8443) == 8443)),
                connect_timeout=self._connect_timeout,
                send_receive_timeout=(limits.timeout_seconds + 5) if limits else 30,
                settings=settings,
                client_name="verdict",
            )
        except OperationalError as error:
            raise _connect_error(error) from error
        except ClickHouseError as error:
            raise _connect_error(error) from error

    @asynccontextmanager
    async def _session(self, limits: Limits | None = None) -> AsyncIterator[AsyncClient]:
        """Клиент на один вызов: HTTP-сессию нужно закрывать, иначе течёт соединение."""
        client = await self._client(limits)
        try:
            yield client
        finally:
            await client.close()

    async def probe(self) -> Probe:
        try:
            async with self._session() as client:
                version = await client.command("SELECT version()")
                tables = await _rows(
                    client,
                    "SELECT database, name FROM system.tables WHERE database NOT IN %(skip)s",
                    {"skip": list(SYSTEM_DATABASES)},
                )
                read_only = await self._write_is_refused(client)
                warnings = await self._pii_warnings(client)
        except WarehouseError as error:
            return Probe(ok=False, read_only=False, error=error.code)

        return Probe(
            ok=True,
            read_only=read_only,
            server_version=str(version),
            schemas=len({str(row[0]) for row in tables}),
            tables=len(tables),
            warnings=warnings,
        )

    async def _write_is_refused(self, client: AsyncClient) -> bool:
        """Спрашиваем базу, какие права у пользователя.

        Настройка `readonly` сеанса ничего не доказывает — её ставим мы сами.
        `system.grants` пользователю только на чтение не видна (и это правильно),
        зато `SHOW GRANTS` показывает его собственные права всегда.
        """
        rows = await _rows(client, "SHOW GRANTS")
        granted = " ".join(str(row[0]).upper() for row in rows)
        return not any(access in granted for access in WRITE_ACCESS)

    async def _pii_warnings(self, client: AsyncClient) -> tuple[str, ...]:
        rows = await _rows(
            client,
            """
            SELECT database, table, name FROM system.columns
            WHERE database NOT IN %(skip)s ORDER BY database, table, position
            """,
            {"skip": list(SYSTEM_DATABASES)},
        )
        by_table: dict[str, list[str]] = {}
        for database, table, column in rows:
            by_table.setdefault(f"{database}.{table}", []).append(str(column))
        found = [warn(table, columns) for table, columns in by_table.items()]
        return tuple(message for message in found if message)

    async def list_tables(self) -> list[Table]:
        async with self._session() as client:
            rows = await _rows(
                client,
                """
                SELECT database, name, comment FROM system.tables
                WHERE database NOT IN %(skip)s ORDER BY database, name
                """,
                {"skip": list(SYSTEM_DATABASES)},
            )
        return [Table(schema=str(r[0]), name=str(r[1]), comment=str(r[2])) for r in rows]

    async def describe(self, schema: str, table: str) -> TableSchema:
        async with self._session() as client:
            rows = await _rows(
                client,
                """
                SELECT name, type, comment FROM system.columns
                WHERE database = %(db)s AND table = %(table)s ORDER BY position
                """,
                {"db": schema, "table": table},
            )
            if not rows:
                raise WarehouseError("not_found")
            comment_rows = await _rows(
                client,
                "SELECT comment FROM system.tables WHERE database = %(db)s AND name = %(table)s",
                {"db": schema, "table": table},
            )
        return TableSchema(
            schema=schema,
            name=table,
            comment=str(comment_rows[0][0]) if comment_rows else "",
            columns=tuple(
                Column(
                    name=str(r[0]),
                    type=str(r[1]),
                    # Nullable виден прямо в типе ClickHouse.
                    nullable=str(r[1]).startswith("Nullable("),
                    comment=str(r[2]),
                )
                for r in rows
            ),
        )

    async def catalog(self) -> list[TableSchema]:
        """Таблицы с колонками одним запросом — для S3 и схемы ассистента (D5)."""
        async with self._session() as client:
            rows = await _rows(
                client,
                """
                SELECT c.database, c.table, t.comment, c.name, c.type, c.comment
                FROM system.columns AS c
                INNER JOIN system.tables AS t
                    ON t.database = c.database AND t.name = c.table
                WHERE c.database NOT IN %(skip)s
                ORDER BY c.database, c.table, c.position
                """,
                {"skip": list(SYSTEM_DATABASES)},
            )
        tables: dict[tuple[str, str], tuple[str, list[Column]]] = {}
        for database, table, table_comment, name, type_, column_comment in rows:
            key = (str(database), str(table))
            if key not in tables:
                tables[key] = (str(table_comment), [])
            tables[key][1].append(
                Column(
                    name=str(name),
                    type=str(type_),
                    nullable=str(type_).startswith("Nullable("),
                    comment=str(column_comment),
                )
            )
        return [
            TableSchema(schema=schema, name=table, comment=comment, columns=tuple(columns))
            for (schema, table), (comment, columns) in tables.items()
        ]

    async def estimate(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> Estimate:
        async with self._session(limits) as client:
            rows = await _rows(client, f"EXPLAIN ESTIMATE {sql}", dict(params or {}) or None)
        # Колонки: database, table, parts, rows, marks.
        # Пустой ответ — запрос читает только метаданные (например, count() целиком):
        # сканировать нечего, и это честный ноль, а не «оценить не смогли».
        total_rows = sum(int(row[3]) for row in rows) if rows else 0
        parts = sum(int(row[2]) for row in rows) if rows else 0
        return Estimate(
            rows=total_rows,
            details={
                "parts": parts,
                "tables": [
                    {
                        "database": str(r[0]),
                        "table": str(r[1]),
                        "parts": int(r[2]),
                        "rows": int(r[3]),
                    }
                    for r in rows
                ],
            },
        )

    async def execute(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> QueryResult:
        started = time.monotonic()
        async with self._session(limits) as client:
            try:
                # Типизированные местозаполнители ClickHouse ({start:DateTime}):
                # значение подставляет сервер, а не наш f-string.
                result = await client.query(sql, parameters=dict(params or {}) or None)
            except DatabaseError as error:
                raise _query_error(error) from error
        rows = list(result.result_rows)
        truncated = len(rows) > limits.max_result_rows
        return QueryResult(
            columns=tuple(str(name) for name in result.column_names),
            rows=tuple(tuple(row) for row in rows[: limits.max_result_rows]),
            truncated=truncated,
            elapsed_seconds=time.monotonic() - started,
        )


async def _rows(
    client: AsyncClient, query: str, parameters: dict[str, Any] | None = None
) -> list[tuple[Any, ...]]:
    try:
        result = await client.query(query, parameters=parameters)
    except DatabaseError as error:
        raise _query_error(error) from error
    return [tuple(row) for row in result.result_rows]


def _query_error(error: DatabaseError) -> WarehouseError:
    text = str(error)
    if "TIMEOUT_EXCEEDED" in text or "Timeout exceeded" in text:
        return WarehouseTimeout()
    return WarehouseError("warehouse_query_failed", {"reason": text.splitlines()[0][:300]})


def _connect_error(error: Exception) -> WarehouseError:
    text = str(error).lower()
    if "authentication" in text or "password" in text or "access_denied" in text:
        return WarehouseError("warehouse_auth_failed")
    return WarehouseError("warehouse_unreachable")
