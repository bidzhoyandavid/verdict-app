"""Отчёт по прогону анализа (S12, S12b).

Только агрегаты и выводы кода: числа по группам, дням и корзинам, SQL и его
журнал. Строк данных и идентификаторов единиц здесь нет (ТЗ 9).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from verdict.modules.tests.models import DecisionKind


class PersonOut(BaseModel):
    id: uuid.UUID
    name: str


class ReportMetricOut(BaseModel):
    metric_id: str
    # Пусто, если метрику удалили из каталога после анализа: id остаётся.
    name: str | None
    role: str
    metric_type: str
    direction: str
    method: dict[str, Any]
    comparisons: list[dict[str, Any]]
    outliers: dict[str, Any] | None
    dynamics: dict[str, Any]


class ReportQueryOut(BaseModel):
    """Запрос анализа одной метрики — вкладка «Запросы» (S12b)."""

    metric_id: str
    metric_name: str | None
    status: str
    sql: str
    params: dict[str, Any]
    elapsed_ms: int | None
    result_rows: int | None
    estimate_bytes: int | None
    estimate_cost: float | None
    run_by: PersonOut | None
    cost_confirmed_by: PersonOut | None
    cost_confirmed_at: datetime | None
    # Структура ответа (имена и типы колонок) и числа о данных — без значений.
    columns: list[dict[str, Any]]
    facts: dict[str, Any]
    finished_at: datetime | None


class DataDeviationOut(BaseModel):
    """Расхождение данных с планом и ответ человека на вопрос о нём (S11)."""

    code: str
    facts: dict[str, Any]
    answer: str | None
    answered_by: PersonOut | None
    answered_at: datetime | None


class ExtraCheckOut(BaseModel):
    """Проверка по просьбе в чате (S12): не замена метода плана, вывод не меняет."""

    run_id: uuid.UUID
    status: str
    request: str
    requested_by: PersonOut | None
    created_at: datetime
    finished_at: datetime | None
    variations: list[dict[str, Any]]
    # Вопросы, которые конвейер задал бы при анализе: у проверки — оговорки.
    questions: list[str]
    verdict: dict[str, Any]
    groups: dict[str, int]
    metrics: list[dict[str, Any]]
    error_code: str


class ConclusionDecisionOut(BaseModel):
    """Решение по выводу: возврат с вопросом или одобрение — с тем, кто решил."""

    decision: str
    comment: str
    reviewer: PersonOut | None
    run_id: uuid.UUID | None
    created_at: datetime


class ConclusionReviewOut(BaseModel):
    """Проверка вывода (S12): кто проверяет, может ли смотрящий решить, история."""

    reviewers: list[PersonOut]
    can_decide: bool
    needs_early_confirmation: bool
    history: list[ConclusionDecisionOut]


class ConclusionIn(BaseModel):
    run_id: uuid.UUID
    comment: str = Field(default="", max_length=4000)
    # «Выкатывать» после досрочной остановки — только явным решением аналитика.
    confirm_early_ship: bool = False


class ConclusionReturnIn(BaseModel):
    run_id: uuid.UUID
    comment: str = Field(min_length=1, max_length=4000)


class ReportOut(BaseModel):
    run_id: uuid.UUID
    test_id: uuid.UUID
    plan_version_id: uuid.UUID
    source: str
    dataset: dict[str, Any] | None
    finished_at: datetime | None
    alpha: float
    control: str
    variants: list[str]
    groups: dict[str, int]
    verdict: dict[str, Any]
    metrics: list[ReportMetricOut]
    checks: list[dict[str, Any]]
    segments: list[dict[str, Any]]
    # Отклонения из инструкций (15.5) и кто их подтвердил.
    instructions: list[dict[str, Any]]
    instructions_confirmed_by: PersonOut | None
    instructions_confirmed_at: datetime | None
    data_deviations: list[DataDeviationOut]
    queries: list[ReportQueryOut]
    extra_checks: list[ExtraCheckOut]
    review: ConclusionReviewOut
    # Plotly JSON: `effect:<metric>`, `cumulative:<metric>`, `daily:<metric>`,
    # `distribution:<metric>`, `segments:<n>`.
    charts: dict[str, dict[str, Any]]


class DecisionIn(BaseModel):
    """Решение команды (S14): по выводу на экране, с обоснованием."""

    run_id: uuid.UUID
    kind: DecisionKind
    reason: str = Field(min_length=1, max_length=4000)
    # Только для «продлить»: новый срок теста целиком, в днях.
    duration_days: int | None = Field(default=None, ge=1, le=365)


class DecisionOut(BaseModel):
    id: uuid.UUID
    kind: DecisionKind
    reason: str
    decided_by: PersonOut | None
    analysis_run_id: uuid.UUID
    plan_change_id: uuid.UUID | None
    created_at: datetime


class DecisionStateOut(BaseModel):
    """S14 для конкретного человека: можно ли решать, что закрыто, история."""

    can_decide: bool
    ship_needs_analyst: bool
    duration_days: int | None
    extension_pending: bool
    history: list[DecisionOut]
