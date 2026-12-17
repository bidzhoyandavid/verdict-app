"""Схемы API каталога метрик и библиотеки примеров (S4, S4b, S5, S5b).

Строк данных в ответах нет нигде: проверка на данных возвращает оценку,
структуру ответа и агрегаты (ТЗ 9, раздел 14).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from verdict.modules.catalog.models import (
    CatalogStatus,
    MetricDirection,
    MetricType,
    MetricUnit,
    SqlStatus,
)
from verdict.modules.warehouse.models import QueryStatus

Title = Field(max_length=200)
Sql = Field(max_length=100_000)


class MetricIn(BaseModel):
    """Поля формы S4b-1, кроме SQL: SQL живёт в версии."""

    name: str = Title
    unit: MetricUnit
    metric_type: MetricType
    direction: MetricDirection
    definition: str = Field(default="", max_length=4000)
    aliases: list[str] = Field(default_factory=list, max_length=50)


class SqlVersionIn(BaseModel):
    """Новая версия эталонного SQL. Диалект нужен, если подключения нет (S4)."""

    sql: str = Sql
    connection_id: uuid.UUID | None = None
    dialect: str = Field(default="", max_length=20)


class VersionOut(BaseModel):
    id: uuid.UUID
    number: int
    sql: str
    dialect: str
    connection_id: uuid.UUID | None = None
    # Параметры шаблона, найденные разбором: {start}, {end}, {experiment}…
    params: list[str] = Field(default_factory=list)
    created_by: uuid.UUID | None = None
    created_at: datetime
    verified_by: uuid.UUID | None = None
    verified_at: datetime | None = None


class MetricOut(BaseModel):
    id: uuid.UUID
    name: str
    aliases: list[str] = Field(default_factory=list)
    definition: str = ""
    unit: MetricUnit
    metric_type: MetricType
    direction: MetricDirection
    status: CatalogStatus
    # Статус SQL — вывод из версий, а не колонка (S4).
    sql_status: SqlStatus
    version_count: int = 0
    created_by: uuid.UUID | None = None
    created_at: datetime
    archived_at: datetime | None = None


class MetricCardOut(MetricOut):
    """Карточка метрики: то же плюс версии, от новой к старой (S4b)."""

    versions: list[VersionOut] = Field(default_factory=list)


class MetricsOut(BaseModel):
    metrics: list[MetricOut] = Field(default_factory=list)


class CheckIn(BaseModel):
    """Чем проверять версию на данных (S4b-2).

    Без периода берётся короткий по умолчанию: проверяется SQL, а не
    считается метрика.
    """

    start: datetime | None = None
    end: datetime | None = None
    experiment: str = Field(default="", max_length=200)
    exposure: str = Field(default="", max_length=200)


class CheckRunOut(BaseModel):
    """Проверка на данных: оценка, итог, агрегаты. Строк ответа здесь нет."""

    id: uuid.UUID
    status: QueryStatus
    object_type: str = ""
    object_id: uuid.UUID | None = None
    # Шаг 1 (правило 15.1): сколько это будет стоить.
    estimate_rows: int | None = None
    estimate_bytes: int | None = None
    estimate_cost: float | None = None
    over_limit: bool = False
    needs_confirmation: bool = False
    # Шаг 2: что получилось.
    result_rows: int | None = None
    result_shape: dict[str, Any] = Field(default_factory=dict)
    result_aggregates: dict[str, Any] = Field(default_factory=dict)
    elapsed_ms: int | None = None
    error_code: str = ""
    created_at: datetime
    finished_at: datetime | None = None
