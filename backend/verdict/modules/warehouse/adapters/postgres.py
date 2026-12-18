"""Адаптер PostgreSQL (tech-spec 4, правило 15.1).

Только чтение держится двумя рубежами: `sqlguard` до отправки и сама база —
транзакция `READ ONLY` плюс `statement_timeout`. Оценка до выполнения — `EXPLAIN`
в формате JSON: оттуда берутся ожидаемые строки и стоимость.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from psycopg import sql as pgsql
from psycopg.rows import tuple_row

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

# Схемы самого PostgreSQL: таблиц компании в них нет.
SYSTEM_SCHEMAS = ("pg_catalog", "information_schema", "pg_toast")


class PostgresAdapter:
    def __init__(self, credentials: Credentials, *, connect_timeout: int = 10) -> None:
        self._credentials = credentials
        self._connect_timeout = connect_timeout

    def _conninfo(self) -> str:
        c = self._credentials
        return psycopg.conninfo.make_conninfo(
            host=c.host,
            port=c.port or 5432,
            dbname=c.database,
            user=c.username,
            password=c.secret,
            connect_timeout=self._connect_timeout,
            application_name="verdict",
            **{key: value for key, value in c.options.items() if key in {"sslmode"}},
        )

    @asynccontextmanager
    async def _connect(
        self, limits: Limits | None = None
    ) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        """Соединение в режиме «только чтение» с таймаутом запроса."""
        try:
            conn = await psycopg.AsyncConnection.connect(
                self._conninfo(), autocommit=True, row_factory=tuple_row
            )
        except psycopg.OperationalError as error:
            raise _connect_error(error) from error
        try:
            timeout_ms = (limits.timeout_seconds if limits else 30) * 1000
            await conn.execute(
                pgsql.SQL("SET statement_timeout = {}").format(pgsql.Literal(timeout_ms))
            )
            # Транзакция только на чтение: даже пропущенный guard'ом INSERT упадёт здесь.
            await conn.execute("SET default_transaction_read_only = on")
            yield conn
        finally:
            await conn.close()

    async def probe(self) -> Probe:
        try:
            async with self._connect() as conn:
                version = await _scalar(conn, "SHOW server_version")
                tables = await _fetch(
                    conn,
                    """
                    SELECT table_schema, table_name
                    FROM information_schema.tables
                    WHERE table_type = 'BASE TABLE' AND table_schema <> ALL(%s)
                    ORDER BY table_schema, table_name
                    """,
                    (list(SYSTEM_SCHEMAS),),
                )
                read_only = await self._write_is_refused(conn)
                warnings = await self._pii_warnings(conn)
        except WarehouseError as error:
            return Probe(ok=False, read_only=False, error=error.code)

        return Probe(
            ok=True,
            read_only=read_only,
            server_version=str(version),
            schemas=len({row[0] for row in tables}),
            tables=len(tables),
            warnings=warnings,
        )

    async def _write_is_refused(self, conn: psycopg.AsyncConnection[Any]) -> bool:
        """Проверяем правами базы, а не доверием: может ли пользователь писать.

        `has_table_privilege` врёт реже, чем попытка записи: таблицу создавать
        незачем, а права видны напрямую.
        """
        rows = await _fetch(
            conn,
            """
            SELECT count(*)
            FROM information_schema.tables t
            WHERE t.table_type = 'BASE TABLE' AND t.table_schema <> ALL(%s)
              AND (
                has_table_privilege(format('%%I.%%I', t.table_schema, t.table_name), 'INSERT')
                OR has_table_privilege(format('%%I.%%I', t.table_schema, t.table_name), 'UPDATE')
                OR has_table_privilege(format('%%I.%%I', t.table_schema, t.table_name), 'DELETE')
              )
            """,
            (list(SYSTEM_SCHEMAS),),
        )
        writable = int(rows[0][0]) if rows else 0
        is_superuser = await _scalar(conn, "SELECT current_setting('is_superuser')")
        return writable == 0 and str(is_superuser).lower() == "off"

    async def _pii_warnings(self, conn: psycopg.AsyncConnection[Any]) -> tuple[str, ...]:
        rows = await _fetch(
            conn,
            """
            SELECT table_schema, table_name, column_name
            FROM information_schema.columns
            WHERE table_schema <> ALL(%s)
            ORDER BY table_schema, table_name, ordinal_position
            """,
            (list(SYSTEM_SCHEMAS),),
        )
        by_table: dict[str, list[str]] = {}
        for schema, table, column in rows:
            by_table.setdefault(f"{schema}.{table}", []).append(str(column))
        found = [warn(table, columns) for table, columns in by_table.items()]
        return tuple(message for message in found if message)

    async def list_tables(self) -> list[Table]:
        async with self._connect() as conn:
            rows = await _fetch(
                conn,
                """
                SELECT c.relnamespace::regnamespace::text AS schema_name,
                       c.relname,
                       coalesce(obj_description(c.oid), '')
                FROM pg_class c
                WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
                  AND c.relnamespace::regnamespace::text <> ALL(%s)
                ORDER BY 1, 2
                """,
                (list(SYSTEM_SCHEMAS),),
            )
        return [Table(schema=str(r[0]), name=str(r[1]), comment=str(r[2])) for r in rows]

    async def describe(self, schema: str, table: str) -> TableSchema:
        async with self._connect() as conn:
            rows = await _fetch(
                conn,
                """
                SELECT a.attname,
                       format_type(a.atttypid, a.atttypmod),
                       NOT a.attnotnull,
                       coalesce(col_description(a.attrelid, a.attnum), '')
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                WHERE c.relnamespace::regnamespace::text = %s AND c.relname = %s
                  AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY a.attnum
                """,
                (schema, table),
            )
            comment = await _scalar(
                conn,
                # quote_ident, а не format('%I.%I'): psycopg сам разбирает %-шаблоны.
                "SELECT coalesce(obj_description("
                "to_regclass(quote_ident(%s) || '.' || quote_ident(%s))), '')",
                (schema, table),
            )
        if not rows:
            raise WarehouseError("not_found")
        return TableSchema(
            schema=schema,
            name=table,
            comment=str(comment or ""),
            columns=tuple(
                Column(name=str(r[0]), type=str(r[1]), nullable=bool(r[2]), comment=str(r[3]))
                for r in rows
            ),
        )

    async def catalog(self) -> list[TableSchema]:
        """Все видимые пользователю таблицы с колонками — одним запросом.

        Экран S3 выбирает по нему видимые таблицы и колонки, ассистент получает
        из него схему (D5). Отдельный `describe` на таблицу был бы сотней
        запросов на витрину средних размеров.
        """
        async with self._connect() as conn:
            rows = await _fetch(
                conn,
                """
                SELECT c.relnamespace::regnamespace::text AS schema_name,
                       c.relname,
                       coalesce(obj_description(c.oid), ''),
                       a.attname,
                       format_type(a.atttypid, a.atttypmod),
                       NOT a.attnotnull,
                       coalesce(col_description(a.attrelid, a.attnum), '')
                FROM pg_class c
                JOIN pg_attribute a ON a.attrelid = c.oid
                WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
                  AND c.relnamespace::regnamespace::text <> ALL(%s)
                  AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY 1, 2, a.attnum
                """,
                (list(SYSTEM_SCHEMAS),),
            )
        return _group_columns(rows)

    async def estimate(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> Estimate:
        async with self._connect(limits) as conn:
            # VERBOSE — ради схемы таблицы: без неё не узнать её размер.
            rows = await _fetch(
                conn, f"EXPLAIN (FORMAT JSON, VERBOSE) {sql}", dict(params or {}) or None
            )
            plan = rows[0][0]
            if isinstance(plan, str):
                plan = json.loads(plan)
            root = plan[0]["Plan"]
            scanned = await _scanned_rows(conn, root)
        return Estimate(
            rows=scanned,
            cost=float(root.get("Total Cost", 0.0)),
            details={"node": root.get("Node Type", ""), "plan": plan},
        )

    async def execute(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> QueryResult:
        started = time.monotonic()
        async with self._connect(limits) as conn, conn.cursor() as cursor:
            try:
                # Значения шаблона связывает psycopg (%(name)s): в текст запроса
                # они не попадают, поэтому инъекции через них нет.
                await cursor.execute(sql, dict(params or {}) or None)
                rows = await cursor.fetchmany(limits.max_result_rows + 1)
            except psycopg.errors.QueryCanceled as error:
                raise WarehouseTimeout({"timeout_seconds": limits.timeout_seconds}) from error
            except psycopg.Error as error:
                raise WarehouseError(
                    "warehouse_query_failed", {"reason": _message(error)}
                ) from error
            columns = tuple(description.name for description in cursor.description or ())

        truncated = len(rows) > limits.max_result_rows
        return QueryResult(
            columns=columns,
            rows=tuple(tuple(row) for row in rows[: limits.max_result_rows]),
            truncated=truncated,
            elapsed_seconds=time.monotonic() - started,
        )


def _nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


# Служебные байты строки на странице: заголовок (24) и указатель (4).
ROW_OVERHEAD_BYTES = 28


async def _scanned_rows(conn: psycopg.AsyncConnection[Any], root: dict[str, Any]) -> int:
    """Сколько строк запрос прочитает, а не сколько вернёт (правило 15.1).

    Корень плана у любого агрегата обещает одну строку, а запросы метрик — все
    агрегаты: по нему лимит компании не сработал бы никогда. Последовательное
    чтение читает таблицу целиком, даже если фильтр оставит от неё горсть строк,
    поэтому для него берётся размер таблицы из статистики.
    """
    total = 0
    widest = 0
    for node in _nodes(root):
        planned = int(node.get("Plan Rows", 0))
        widest = max(widest, planned)
        if node.get("Plans"):
            continue
        if node.get("Node Type") == "Seq Scan":
            found = await _fetch(
                conn,
                "SELECT reltuples::bigint, pg_relation_size(c.oid) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = %s AND c.relname = %s",
                (node.get("Schema"), node.get("Relation Name")),
            )
            tuples, size = found[0] if found else (0, 0)
            if tuples < 0:
                # Статистики ещё нет (свежая таблица, autovacuum не дошёл), и план
                # обещает строки после фильтра. Считаем по размеру на диске: грубо,
                # но без этого лимит на такой таблице не сработал бы.
                tuples = size // (int(node.get("Plan Width", 0)) + ROW_OVERHEAD_BYTES)
            planned = max(planned, tuples)
        total += planned
    return max(total, widest)


async def _fetch(
    conn: psycopg.AsyncConnection[Any],
    query: str,
    params: tuple[Any, ...] | dict[str, Any] | None = None,
) -> list[tuple[Any, ...]]:
    async with conn.cursor() as cursor:
        try:
            await cursor.execute(query, params)
            return list(await cursor.fetchall())
        except psycopg.errors.QueryCanceled as error:
            raise WarehouseTimeout() from error
        except psycopg.Error as error:
            raise WarehouseError("warehouse_query_failed", {"reason": _message(error)}) from error


async def _scalar(
    conn: psycopg.AsyncConnection[Any], query: str, params: tuple[Any, ...] | None = None
) -> Any:
    rows = await _fetch(conn, query, params)
    return rows[0][0] if rows else None


def _message(error: psycopg.Error) -> str:
    # Текст ошибки хранилища, без адреса и пароля из строки подключения.
    return str(error).splitlines()[0][:300]


def _connect_error(error: psycopg.OperationalError) -> WarehouseError:
    text = str(error).lower()
    if "password" in text or "authentication" in text or "role" in text:
        return WarehouseError("warehouse_auth_failed")
    return WarehouseError("warehouse_unreachable")


def _group_columns(rows: list[tuple[Any, ...]]) -> list[TableSchema]:
    """Строки «таблица + колонка» — в таблицы с колонками, порядок сохраняется."""
    tables: dict[tuple[str, str], tuple[str, list[Column]]] = {}
    for schema, table, comment, name, type_, nullable, column_comment in rows:
        key = (str(schema), str(table))
        if key not in tables:
            tables[key] = (str(comment), [])
        tables[key][1].append(
            Column(
                name=str(name),
                type=str(type_),
                nullable=bool(nullable),
                comment=str(column_comment),
            )
        )
    return [
        TableSchema(schema=schema, name=table, comment=comment, columns=tuple(columns))
        for (schema, table), (comment, columns) in tables.items()
    ]
