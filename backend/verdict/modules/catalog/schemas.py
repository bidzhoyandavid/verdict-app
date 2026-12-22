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
    # Текст причины на языке пользователя: код — для ветвления, текст — для экрана.
    error_message: str = ""
    created_at: datetime
    finished_at: datetime | None = None


class ExampleIn(BaseModel):
    """Форма примера запроса (S5b). Подключение обязательно: без него нет диалекта."""

    title: str = Title
    connection_id: uuid.UUID
    when_to_use: str = Field(max_length=4000)
    sql: str = Sql


class ExampleVersionIn(BaseModel):
    """Новая версия примера: S5b показывает разницу со старой, старая цела."""

    when_to_use: str = Field(max_length=4000)
    sql: str = Sql


class ProposeExampleIn(ExampleIn):
    """Точка входа M4: исправленный запрос из теста уходит в библиотеку.

    `origin` — откуда пришло: id теста, шага, запроса. Без него принимающий не
    поймёт, что именно исправляли.
    """

    origin: dict[str, str] = Field(default_factory=dict)


class RenameIn(BaseModel):
    """Переименование примера. SQL меняется версиями, а не правкой записи."""

    title: str = Title


class DeclineIn(BaseModel):
    reason: str = Field(default="", max_length=500)


class ExampleVersionOut(BaseModel):
    id: uuid.UUID
    number: int
    when_to_use: str
    sql: str
    dialect: str
    # Таблицы определяет разбор запроса, а не автор формы (S5b).
    tables: list[str] = Field(default_factory=list)
    params: list[str] = Field(default_factory=list)
    created_by: uuid.UUID | None = None
    created_at: datetime
    verified_by: uuid.UUID | None = None
    verified_at: datetime | None = None


class ExampleOut(BaseModel):
    id: uuid.UUID
    title: str
    connection_id: uuid.UUID
    status: CatalogStatus
    sql_status: SqlStatus
    origin: dict[str, Any] = Field(default_factory=dict)
    version_count: int = 0
    # Таблицы последней версии — по ним ищут пример в списке S5.
    tables: list[str] = Field(default_factory=list)
    created_by: uuid.UUID | None = None
    created_at: datetime
    archived_at: datetime | None = None


class ExampleCardOut(ExampleOut):
    versions: list[ExampleVersionOut] = Field(default_factory=list)


class ExamplesOut(BaseModel):
    examples: list[ExampleOut] = Field(default_factory=list)


class DiffOut(BaseModel):
    """Разница двух версий примера для S5b: единый diff, как его читает человек."""

    version_id: uuid.UUID
    number: int
    compared_to: uuid.UUID | None = None
    compared_to_number: int | None = None
    sql_diff: list[str] = Field(default_factory=list)
    when_to_use_diff: list[str] = Field(default_factory=list)
