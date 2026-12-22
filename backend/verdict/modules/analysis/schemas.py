"""Схемы API анализа и файлов-источников (S11a, S11).

Строк данных в ответах нет: у запроса — SQL, оценка и статус, у файла — имена
и типы колонок, у прогона — шаги и числа (ТЗ 9).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from verdict.modules.analysis.models import AnalysisSource, AnalysisStatus
from verdict.modules.warehouse.models import QueryStatus


class AnalysisIn(BaseModel):
    source: AnalysisSource
    dataset_id: uuid.UUID | None = None


class AnswersIn(BaseModel):
    """Ответы на вопросы конвейера: id вопроса → continue или stop."""

    answers: dict[str, str] = Field(min_length=1, max_length=20)


class DeviationsIn(BaseModel):
    """Отклонения прогона целиком. Форму каждого проверяет `deviations.parse`:
    один закрытый список и для экрана, и для ассистента."""

    deviations: list[dict[str, Any]] = Field(max_length=20)


class AnalysisQueryOut(BaseModel):
    """Запрос анализа одной метрики: S11a показывает SQL, объём и стоимость."""

    id: uuid.UUID
    status: QueryStatus
    sql: str
    estimate_rows: int | None
    estimate_bytes: int | None
    estimate_cost: float | None
    over_limit: bool
    error_code: str
    error_message: str = ""


class AnalysisMetricOut(BaseModel):
    metric_id: uuid.UUID
    role: str
    metric_type: str
    metric_version_id: uuid.UUID | None = None
    # Почему метрики нет в расчёте: metric_sql_unverified.
    skipped: str | None = None
    # SQL метрики заменён отклонением: S11a подсвечивает запрос.
    sql_edited: bool = False
    query: AnalysisQueryOut | None = None


class AnalysisRunOut(BaseModel):
    id: uuid.UUID
    status: AnalysisStatus
    source: AnalysisSource
    dataset_id: uuid.UUID | None
    plan_version_id: uuid.UUID
    metrics: list[AnalysisMetricOut]
    deviations: list[dict[str, Any]]
    confirmed_by: uuid.UUID | None
    confirmed_at: datetime | None
    steps: list[dict[str, Any]]
    questions: list[dict[str, Any]]
    results: dict[str, Any]
    error_code: str
    error_message: str = ""
    created_by: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # Может ли этот человек подтвердить отклонения (15.5): кнопку рисует экран.
    can_confirm: bool


class DatasetOut(BaseModel):
    id: uuid.UUID
    filename: str
    file_format: str
    size_bytes: int
    rows: int
    columns: list[dict[str, str]]
    column_map: dict[str, Any]
    created_at: datetime


class MetricColumnsIn(BaseModel):
    value: str | None = None
    numerator: str | None = None
    denominator: str | None = None


class ColumnMapIn(BaseModel):
    """Какая колонка файла что значит. Ключи метрик — их id из плана сравнений."""

    unit_id: str = Field(min_length=1, max_length=255)
    variant: str = Field(min_length=1, max_length=255)
    # День события: строки файла — единица × день, отчёт рисует динамику (ADR-0006).
    day: str | None = Field(default=None, min_length=1, max_length=255)
    segments: dict[str, str] = Field(default_factory=dict, max_length=20)
    metrics: dict[uuid.UUID, MetricColumnsIn] = Field(default_factory=dict, max_length=50)

    def as_map(self) -> dict[str, Any]:
        mapped: dict[str, Any] = {
            "unit_id": self.unit_id,
            "variant": self.variant,
            "segments": dict(self.segments),
            "metrics": {
                str(metric_id): columns.model_dump(exclude_none=True)
                for metric_id, columns in self.metrics.items()
            },
        }
        if self.day:
            mapped["day"] = self.day
        return mapped
