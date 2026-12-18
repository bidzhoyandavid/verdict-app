"""Схемы API тестов и плана (S6, S7, S8).

Строк данных в ответах нет: предрасчёт — числа, запрос базовых значений —
ссылка на журнал, агрегаты — числа (ТЗ 9, раздел 14).

Состав плана задаётся здесь, а не базой: в таблице он лежит документом JSONB,
потому что замораживать и сравнивать нужно документ целиком, а что в нём
допустимо — договор API. Лишнее поле отклоняется, иначе через год в планах
будет десяток синонимов одного и того же.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from verdict.modules.tests.models import BoardColumn, Platform, RandomizationUnit, TestStatus

Name = Field(max_length=200)
Text = Field(default="", max_length=4000)


class PlanDoc(BaseModel):
    """Поля плана теста (раздел 14, экран S8). Все необязательные: план растёт.

    `extra="forbid"` намеренно: ассистент пишет в план инструментом
    `update_plan_field`, и опечатка в имени поля должна быть отказом, а не
    новым полем, которого не знает ни один экран.
    """

    model_config = ConfigDict(extra="forbid")

    secondary_metric_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    guardrail_metric_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    randomization_unit: RandomizationUnit | None = None
    variants: int | None = Field(default=None, ge=2, le=10)
    shares: list[float] = Field(default_factory=list, max_length=10)
    audience: str = Text
    exclusions: str = Text
    decision_rule: str = Text
    method: str = Text
    variance_reduction: str = Text
    # Базовые значения: из запроса к витрине или введённые руками (S8).
    baseline_value: float | None = None
    baseline_std: float | None = None
    units_per_day: float | None = None
    expected_effect: float | None = None
    notes: str = Text


class TestIn(BaseModel):
    """Короткая форма S7. Для бэклога обязательно только название и команда."""

    name: str = Name
    team_id: uuid.UUID
    change: str = Text
    hypothesis: str = Text
    audience: str = Text
    platform: Platform = Platform.WEB
    planned_start: date | None = None
    primary_metric_id: uuid.UUID | None = None


class BacklogIn(BaseModel):
    """«+ Идея в бэклог» (S6): название и пара слов, остальное потом."""

    name: str = Name
    team_id: uuid.UUID
    change: str = Text


class PlanIn(BaseModel):
    """Правка полей плана (S8): приходит только то, что меняют.

    Ответы на обязательные вопросы идут отдельным полем: по ним проверяется
    готовность к проверке (T3), и смешивать их с планом нельзя.
    """

    fields: dict[str, Any] = Field(default_factory=dict)
    answers: dict[str, Any] = Field(default_factory=dict)
    # Пересчитать предрасчёт после правки: по умолчанию да — поле плана меняет
    # числа, и показывать старые нельзя (S8).
    recompute: bool = True


class CardOut(BaseModel):
    """Карточка канбана (S6)."""

    id: uuid.UUID
    name: str
    status: TestStatus
    column: BoardColumn
    team_id: uuid.UUID
    author_id: uuid.UUID | None
    reviewer_id: uuid.UUID | None
    primary_metric_id: uuid.UUID | None
    platform: Platform
    planned_start: date | None
    waiting_days: int
    status_changed_at: datetime


class ColumnOut(BaseModel):
    column: BoardColumn
    count: int
    tests: list[CardOut]


class BoardOut(BaseModel):
    columns: list[ColumnOut]


class EstimateOut(BaseModel):
    """Предрасчёт (T7): считает код, не модель."""

    metric_type: str
    baseline: float
    mde_absolute: float
    mde_relative: float | None
    alpha: float
    power: float
    comparisons: int
    alpha_per_comparison: float
    sample_per_group: int
    sample_total: int
    days: int | None
    units_per_day: float | None
    shares: list[float]


class PlanVersionOut(BaseModel):
    id: uuid.UUID
    number: int
    plan: dict[str, Any]
    estimate: dict[str, Any]
    answers: dict[str, Any]
    metric_version_id: uuid.UUID | None
    example_version_id: uuid.UUID | None
    baseline_run_id: uuid.UUID | None
    created_by: uuid.UUID | None
    created_at: datetime
    frozen_at: datetime | None


class OverlapOut(BaseModel):
    test_id: uuid.UUID
    name: str
    status: TestStatus
    reasons: list[str]
    level: str


class SimilarOut(BaseModel):
    """Похожий прошлый тест (H2–H4): подсказка, не значение для плана."""

    test_id: uuid.UUID
    name: str
    status: TestStatus
    change: str
    hypothesis: str
    same_metric: bool
    same_team: bool
    expected_effect: Any = None
    plan_version: int | None = None


class TestOut(BaseModel):
    """Экран теста (S7, S8): сам тест и его нынешний план."""

    id: uuid.UUID
    name: str
    status: TestStatus
    column: BoardColumn
    team_id: uuid.UUID
    change: str
    hypothesis: str
    audience: str
    platform: Platform
    planned_start: date | None
    primary_metric_id: uuid.UUID | None
    author_id: uuid.UUID | None
    reviewer_id: uuid.UUID | None
    waiting_days: int
    can_edit: bool
    missing_answers: list[str]
    plan: PlanVersionOut | None
    plan_versions: int


def validate_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Проверить документ плана по `PlanDoc`; вернуть только заполненные поля.

    Проверка живёт в сервисе, а не только в API: план пишет и экран, и
    инструмент агента `update_plan_field`, и опечатка в имени поля должна быть
    отказом в обоих случаях.
    """
    from pydantic import ValidationError

    from verdict.core.errors import ConflictError

    try:
        checked = PlanDoc.model_validate(plan)
    except ValidationError as error:
        raise ConflictError(
            "plan_field_invalid",
            {
                "errors": [
                    {"field": ".".join(str(part) for part in item["loc"]), "code": item["type"]}
                    for item in error.errors()
                ][:10]
            },
        ) from error
    return checked.model_dump(mode="json", exclude_defaults=True)
