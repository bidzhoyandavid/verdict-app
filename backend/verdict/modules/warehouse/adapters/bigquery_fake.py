"""Записанные ответы BigQuery вместо живого проекта (tech-spec 15, ТЗ 17.4).

Эмулятора BigQuery нет, а живой проект стоит денег и требует ключа, поэтому
адаптер проверяется против записи: та же форма ответов, тот же порт
`BigQueryClient`. Живая проверка — вручную на тестовом проекте перед пилотом.

Запись — JSON: проект и права, таблицы со схемами, байты dry run по запросу
и строки ответа. Неизвестный запрос — ошибка, а не пустой ответ: тест должен
падать, когда код начал спрашивать не то.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from verdict.modules.warehouse.adapters.base import (
    Column,
    Table,
    TableSchema,
    WarehouseError,
    WarehouseTimeout,
)
from verdict.modules.warehouse.adapters.bigquery import DryRun, Project, Rows


class UnknownQueryError(AssertionError):
    """Запрос, которого нет в записи: поведение кода изменилось."""


class RecordedColumn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    type: str = "STRING"
    comment: str = ""
    nullable: bool = True


class RecordedTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str
    table: str
    comment: str = ""
    columns: list[RecordedColumn] = []


class RecordedQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str
    bytes_processed: int = 0
    cache_hit: bool = False
    columns: list[str] = []
    rows: list[list[Any]] = []
    # Чем BigQuery ответил бы вместо данных: превышен лимит байт, таймаут, отказ.
    error: str = ""


class BigQueryRecording(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str = "verdict-demo"
    location: str = "EU"
    permissions: list[str] = []
    tables: list[RecordedTable] = []
    queries: list[RecordedQuery] = []

    @classmethod
    def from_file(cls, path: Path) -> BigQueryRecording:
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


class RecordedBigQueryClient:
    """Порт `BigQueryClient` поверх записи.

    Заданные запросы — в `asked`, связанные значения шаблона — в `bound`.
    """

    def __init__(self, recording: BigQueryRecording) -> None:
        self._recording = recording
        self.asked: list[str] = []
        # Чем связывали параметры: тест проверяет, что значения ушли мимо текста.
        self.bound: list[dict[str, Any]] = []

    async def project(self) -> Project:
        return Project(
            project=self._recording.project,
            location=self._recording.location,
            permissions=tuple(self._recording.permissions),
        )

    async def list_tables(self) -> list[Table]:
        return [
            Table(schema=table.dataset, name=table.table, comment=table.comment)
            for table in self._recording.tables
        ]

    async def describe(self, dataset: str, table: str) -> TableSchema:
        for recorded in self._recording.tables:
            if recorded.dataset == dataset and recorded.table == table:
                return TableSchema(
                    schema=dataset,
                    name=table,
                    comment=recorded.comment,
                    columns=tuple(
                        Column(
                            name=column.name,
                            type=column.type,
                            nullable=column.nullable,
                            comment=column.comment,
                        )
                        for column in recorded.columns
                    ),
                )
        raise WarehouseError("not_found")

    async def dry_run(
        self,
        sql: str,
        *,
        maximum_bytes_billed: int | None,
        params: Mapping[str, Any] | None = None,
    ) -> DryRun:
        recorded = self._find(sql)
        self.bound.append(dict(params or {}))
        self._raise_if_error(recorded)
        # Dry run денег не стоит и лимитом не ограничен: он и нужен, чтобы
        # сравнить байты с лимитом до выполнения (правило 15.1).
        return DryRun(bytes_processed=recorded.bytes_processed, cache_hit=recorded.cache_hit)

    async def run(
        self,
        sql: str,
        *,
        maximum_bytes_billed: int | None,
        timeout_seconds: int,
        max_rows: int,
        params: Mapping[str, Any] | None = None,
    ) -> Rows:
        recorded = self._find(sql)
        self.bound.append(dict(params or {}))
        self._raise_if_error(recorded)
        if maximum_bytes_billed is not None and recorded.bytes_processed > maximum_bytes_billed:
            # Так отвечает и настоящий BigQuery: запрос не выполняется вовсе.
            raise WarehouseError(
                "warehouse_query_failed",
                {"reason": "maximumBytesBilled exceeded", "bytes": recorded.bytes_processed},
            )
        return Rows(
            columns=tuple(recorded.columns),
            rows=tuple(tuple(row) for row in recorded.rows[:max_rows]),
            bytes_processed=recorded.bytes_processed,
            cache_hit=recorded.cache_hit,
        )

    def _find(self, sql: str) -> RecordedQuery:
        self.asked.append(sql)
        wanted = _normalize(sql)
        for recorded in self._recording.queries:
            if _normalize(recorded.sql) == wanted:
                return recorded
        raise UnknownQueryError(f"в записи нет запроса: {sql}")

    def _raise_if_error(self, recorded: RecordedQuery) -> None:
        if not recorded.error:
            return
        if recorded.error == "timeout":
            raise WarehouseTimeout()
        raise WarehouseError("warehouse_query_failed", {"reason": recorded.error})


def _normalize(sql: str) -> str:
    return " ".join(sql.split()).rstrip(";").lower()
