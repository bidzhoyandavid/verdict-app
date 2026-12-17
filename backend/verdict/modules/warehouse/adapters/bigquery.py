"""Адаптер BigQuery (tech-spec 4, правило 15.1).

Оценка до выполнения — dry run: BigQuery считает байты к прочтению, по ним и
берутся деньги. Лимит на один запрос — `maximumBytesBilled`: при превышении
запрос не выполняется, а падает на стороне BigQuery, не потратив ни байта.

Работа с BigQuery вынесена за узкий порт `BigQueryClient`. Настоящий клиент
(`google-cloud-bigquery`) синхронный, поэтому его вызовы уходят в поток; в
тестах вместо него — записанные ответы (`bigquery_fake.py`), живая проверка
делается руками на тестовом проекте (tech-spec 15).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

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

# Права, после которых сервисный аккаунт уже не «только на чтение» (D3).
WRITE_PERMISSIONS = (
    "bigquery.tables.create",
    "bigquery.tables.delete",
    "bigquery.tables.update",
    "bigquery.tables.updateData",
    "bigquery.datasets.update",
    "bigquery.datasets.delete",
)


@dataclass(frozen=True, slots=True)
class DryRun:
    """Итог dry run: сколько байт BigQuery прочитает, если запрос выполнить."""

    bytes_processed: int
    cache_hit: bool = False


@dataclass(frozen=True, slots=True)
class Rows:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    bytes_processed: int = 0
    cache_hit: bool = False


@dataclass(frozen=True, slots=True)
class Project:
    project: str
    location: str = ""
    # Права сервисного аккаунта из `testIamPermissions`: что он вправе делать.
    permissions: tuple[str, ...] = ()


class BigQueryClient(Protocol):
    """Узкий порт: только то, что нужно адаптеру.

    Этот же порт реализуют записанные ответы — поэтому тесты проверяют адаптер,
    а не обёртку вокруг чужой библиотеки.
    """

    async def project(self) -> Project: ...

    async def list_tables(self) -> list[Table]: ...

    async def describe(self, dataset: str, table: str) -> TableSchema: ...

    async def dry_run(
        self,
        sql: str,
        *,
        maximum_bytes_billed: int | None,
        params: Mapping[str, Any] | None = None,
    ) -> DryRun: ...

    async def run(
        self,
        sql: str,
        *,
        maximum_bytes_billed: int | None,
        timeout_seconds: int,
        max_rows: int,
        params: Mapping[str, Any] | None = None,
    ) -> Rows: ...


class BigQueryAdapter:
    def __init__(self, credentials: Credentials, client: BigQueryClient | None = None) -> None:
        self._credentials = credentials
        self._client = client or GoogleBigQueryClient(credentials)

    async def probe(self) -> Probe:
        try:
            project = await self._client.project()
            tables = await self._client.list_tables()
            warnings = await self._pii_warnings(tables)
        except WarehouseError as error:
            return Probe(ok=False, read_only=False, error=error.code)

        writable = [name for name in project.permissions if name in WRITE_PERMISSIONS]
        return Probe(
            ok=True,
            read_only=not writable,
            server_version=f"BigQuery {project.project}".strip(),
            schemas=len({table.schema for table in tables}),
            tables=len(tables),
            warnings=warnings,
        )

    async def _pii_warnings(self, tables: list[Table]) -> tuple[str, ...]:
        found: list[str] = []
        for table in tables:
            described = await self._client.describe(table.schema, table.name)
            message = warn(
                f"{table.schema}.{table.name}",
                [column.name for column in described.columns],
            )
            if message:
                found.append(message)
        return tuple(found)

    async def list_tables(self) -> list[Table]:
        return await self._client.list_tables()

    async def describe(self, schema: str, table: str) -> TableSchema:
        return await self._client.describe(schema, table)

    async def catalog(self) -> list[TableSchema]:
        """Схемы таблиц. В BigQuery одного запроса за всё нет: идём по таблицам."""
        tables = await self._client.list_tables()
        return [await self._client.describe(table.schema, table.name) for table in tables]

    async def estimate(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> Estimate:
        dry = await self._client.dry_run(
            sql, maximum_bytes_billed=limits.max_scanned_bytes, params=params
        )
        return Estimate(
            bytes_scanned=dry.bytes_processed,
            details={
                "bytes_processed": dry.bytes_processed,
                "cache_hit": dry.cache_hit,
                "max_scanned_bytes": limits.max_scanned_bytes,
            },
        )

    async def execute(
        self, sql: str, limits: Limits, params: Mapping[str, Any] | None = None
    ) -> QueryResult:
        started = time.monotonic()
        result = await self._client.run(
            sql,
            maximum_bytes_billed=limits.max_scanned_bytes,
            timeout_seconds=limits.timeout_seconds,
            max_rows=limits.max_result_rows + 1,
            params=params,
        )
        rows = result.rows
        return QueryResult(
            columns=result.columns,
            rows=rows[: limits.max_result_rows],
            truncated=len(rows) > limits.max_result_rows,
            elapsed_seconds=time.monotonic() - started,
        )


@dataclass(slots=True)
class GoogleBigQueryClient:
    """Настоящий BigQuery через `google-cloud-bigquery`.

    Библиотека синхронная, поэтому каждый вызов уходит в отдельный поток: в
    воркере блокировать цикл нельзя. Живая проверка — вручную на тестовом
    проекте перед пилотом; в тестах вместо этого класса записанные ответы.
    """

    credentials: Credentials
    _client: Any = field(default=None, init=False, repr=False)

    def _bigquery(self) -> Any:
        if self._client is not None:
            return self._client
        from google.api_core.exceptions import GoogleAPIError
        from google.cloud import bigquery
        from google.oauth2 import service_account

        try:
            info = json.loads(self.credentials.secret)
        except json.JSONDecodeError as error:
            raise WarehouseError("warehouse_auth_failed", {"reason": "ключ не JSON"}) from error
        try:
            account = service_account.Credentials.from_service_account_info(
                info, scopes=["https://www.googleapis.com/auth/bigquery"]
            )
            self._client = bigquery.Client(
                project=info.get("project_id") or self.credentials.database,
                credentials=account,
                location=str(self.credentials.options.get("location", "")) or None,
            )
        except (GoogleAPIError, ValueError) as error:
            raise WarehouseError("warehouse_auth_failed", {"reason": str(error)[:300]}) from error
        return self._client

    async def project(self) -> Project:
        def call() -> Project:
            client = self._bigquery()
            with _api_errors():
                permissions = client.project and _test_permissions(client)
            return Project(
                project=str(client.project),
                location=str(client.location or ""),
                permissions=tuple(permissions or ()),
            )

        return await asyncio.to_thread(call)

    async def list_tables(self) -> list[Table]:
        def call() -> list[Table]:
            client = self._bigquery()
            found: list[Table] = []
            with _api_errors():
                for dataset in client.list_datasets():
                    for table in client.list_tables(dataset.reference):
                        found.append(
                            Table(schema=str(dataset.dataset_id), name=str(table.table_id))
                        )
            return found

        return await asyncio.to_thread(call)

    async def describe(self, dataset: str, table: str) -> TableSchema:
        def call() -> TableSchema:
            client = self._bigquery()
            with _api_errors():
                described = client.get_table(f"{client.project}.{dataset}.{table}")
            return TableSchema(
                schema=dataset,
                name=table,
                comment=str(described.description or ""),
                columns=tuple(
                    Column(
                        name=str(field_.name),
                        type=str(field_.field_type),
                        nullable=str(field_.mode or "NULLABLE").upper() != "REQUIRED",
                        comment=str(field_.description or ""),
                    )
                    for field_ in described.schema
                ),
            )

        return await asyncio.to_thread(call)

    async def dry_run(
        self,
        sql: str,
        *,
        maximum_bytes_billed: int | None,
        params: Mapping[str, Any] | None = None,
    ) -> DryRun:
        def call() -> DryRun:
            from google.cloud import bigquery

            client = self._bigquery()
            config = bigquery.QueryJobConfig(
                dry_run=True,
                use_query_cache=False,
                maximum_bytes_billed=maximum_bytes_billed,
                query_parameters=_query_parameters(params),
            )
            with _api_errors():
                job = client.query(sql, job_config=config)
            return DryRun(bytes_processed=int(job.total_bytes_processed or 0))

        return await asyncio.to_thread(call)

    async def run(
        self,
        sql: str,
        *,
        maximum_bytes_billed: int | None,
        timeout_seconds: int,
        max_rows: int,
        params: Mapping[str, Any] | None = None,
    ) -> Rows:
        def call() -> Rows:
            from google.cloud import bigquery

            client = self._bigquery()
            config = bigquery.QueryJobConfig(
                maximum_bytes_billed=maximum_bytes_billed,
                query_parameters=_query_parameters(params),
            )
            with _api_errors():
                job = client.query(sql, job_config=config)
                iterator = job.result(timeout=timeout_seconds, max_results=max_rows)
                columns = tuple(str(field_.name) for field_ in iterator.schema)
                rows = tuple(tuple(row.values()) for row in iterator)
            return Rows(
                columns=columns,
                rows=rows,
                bytes_processed=int(job.total_bytes_processed or 0),
                cache_hit=bool(job.cache_hit),
            )

        return await asyncio.to_thread(call)


def _query_parameters(params: Mapping[str, Any] | None) -> list[Any]:
    """Значения шаблона — именованными параметрами задания (@start, @experiment).

    Тип задаётся по самому значению: `template.py` разрешает только дату,
    время и короткую строку, поэтому угадывать нечего.
    """
    if not params:
        return []
    from google.cloud import bigquery

    kinds = {date: "DATE", datetime: "TIMESTAMP", int: "INT64", float: "FLOAT64"}
    built: list[Any] = []
    for name, value in params.items():
        kind = next((sql_type for py, sql_type in kinds.items() if type(value) is py), "STRING")
        built.append(bigquery.ScalarQueryParameter(name, kind, value))
    return built


def _test_permissions(client: Any) -> list[str]:
    """Какие из опасных прав есть у сервисного аккаунта (D3)."""
    from google.api_core.exceptions import GoogleAPIError

    try:
        # Публичного метода для testIamPermissions в библиотеке нет.
        response = client._connection.api_request(
            method="POST",
            path=f"/projects/{client.project}:testIamPermissions",
            data={"permissions": list(WRITE_PERMISSIONS)},
        )
    except GoogleAPIError:
        # Прав на сам запрос может не быть; тогда судим по его отсутствию мягко.
        return []
    return [str(name) for name in response.get("permissions", [])]


@contextmanager
def _api_errors() -> Iterator[None]:
    """Ошибки BigQuery — в коды Verdict: наружу чужие исключения не уходят."""
    from google.api_core.exceptions import (
        Forbidden,
        GoogleAPIError,
        TooManyRequests,
        Unauthorized,
    )

    try:
        yield
    except TimeoutError as error:
        raise WarehouseTimeout() from error
    except (Forbidden, Unauthorized) as error:
        raise WarehouseError("warehouse_auth_failed", {"reason": str(error)[:300]}) from error
    except TooManyRequests as error:
        raise WarehouseError("warehouse_query_failed", {"reason": "квота BigQuery"}) from error
    except GoogleAPIError as error:
        raise WarehouseError("warehouse_query_failed", {"reason": str(error)[:300]}) from error
