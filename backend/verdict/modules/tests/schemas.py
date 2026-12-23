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
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from verdict.modules.tests.models import (
    BoardColumn,
    PlanChangeStatus,
    Platform,
    RandomizationUnit,
    StopReason,
    TestStatus,
    Turn,
)
from verdict.modules.warehouse.models import QueryStatus

Name = Field(max_length=200)
Text = Field(default="", max_length=4000)
# Имена из хранилища клиента: из них код собирает запрос анализа, и всё, кроме
# простого идентификатора, — отказ здесь, а не кавычки и надежда потом.
IDENTIFIER = r"^([A-Za-z_][A-Za-z0-9_]*)?$"
Column = Field(default="", max_length=128, pattern=IDENTIFIER)
ColumnName = Annotated[str, Field(min_length=1, max_length=128, pattern=IDENTIFIER)]
Table = Field(
    default="",
    max_length=400,
    pattern=r"^([A-Za-z_][A-Za-z0-9_-]*(\.[A-Za-z_][A-Za-z0-9_-]*){0,2})?$",
)
# Значения в таблице назначений: идут в запрос параметром, не текстом SQL.
Key = Field(default="", max_length=200)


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
    # CUPED — MLP (решение основателя 2026-12-21): поле есть, анализ его не применяет.
    variance_reduction: str = Text
    # Назначения (этап 7): откуда анализ берёт, кто в какой группе. Указывает
    # автор на дизайне, проверяет аналитик при одобрении.
    assignment_table: str = Table
    assignment_unit_column: str = Column
    assignment_variant_column: str = Column
    # Колонка и ключ теста — если в таблице назначения многих тестов.
    assignment_experiment_column: str = Column
    experiment_key: str = Key
    # Время назначения: анализ берёт единицы, назначенные в период теста.
    assignment_time_column: str = Column
    control_variant: str = Key
    segment_columns: list[ColumnName] = Field(default_factory=list, max_length=10)
    # Базовые значения: из запроса к витрине или введённые руками (S8).
    baseline_value: float | None = None
    baseline_std: float | None = None
    units_per_day: float | None = None
    expected_effect: float | None = None
    # Срок, если он не равен расчётному: появляется при продлении или сокращении.
    duration_days: int | None = Field(default=None, ge=1, le=365)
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


class StoryIn(BaseModel):
    """«Новый тест»: идея своими словами. Остальное выяснит ассистент."""

    team_id: uuid.UUID
    text: str = Field(min_length=1, max_length=8000)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("empty story")
        return value.strip()


class RejectIn(BaseModel):
    """Почему идею не берём. Пустую причину отклоняет сервис."""

    reason: str = Text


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
    code: str | None
    name: str
    status: TestStatus
    column: BoardColumn
    # Идея отклонена: раздел «Бэклог» показывает её отдельно, с причиной.
    rejected_at: datetime | None
    rejected_reason: str
    change: str
    team_id: uuid.UUID
    author_id: uuid.UUID | None
    reviewer_id: uuid.UUID | None
    # От кого ждут хода: один человек или весь пул проверки; пусто — ни от кого.
    waiting_on: list[uuid.UUID]
    # Чей ход: пул, подписавший план, автор с аналитиком (раздел 5) — для подписи «у кого».
    turn: Turn
    primary_metric_id: uuid.UUID | None
    platform: Platform
    planned_start: date | None
    # День запуска и когда пора анализировать; есть у запущенного теста.
    started_on: date | None
    planned_stop: date | None
    # Просьба изменить план ждёт аналитика (15.3).
    change_pending: bool
    waiting_days: int
    # Ход за кем-то дольше двух рабочих дней: красный бейдж S6.
    overdue: bool
    status_changed_at: datetime


class ColumnOut(BaseModel):
    column: BoardColumn
    count: int
    tests: list[CardOut]


class BoardOut(BaseModel):
    # «Сегодня» по поясу компании: по нему карточка считает день теста.
    today: date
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


class ComparedMetricOut(BaseModel):
    metric_id: uuid.UUID
    role: str
    metric_type: str
    method: str


class AnalysisPlanOut(BaseModel):
    """Как тест посчитают (этап 7): метод по метрике и поправки по роли — выбор кода."""

    alpha: float
    variants: int
    comparisons_per_metric: int
    corrections: dict[str, str]
    metrics: list[ComparedMetricOut]


class PlanVersionOut(BaseModel):
    id: uuid.UUID
    number: int
    plan: dict[str, Any]
    estimate: dict[str, Any]
    answers: dict[str, Any]
    analysis: AnalysisPlanOut | None = None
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
    code: str | None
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
    # Номер GR-001; у идеи, которая ещё не была тестом, — пусто.
    code: str | None
    name: str
    status: TestStatus
    column: BoardColumn
    rejected_at: datetime | None
    rejected_reason: str
    team_id: uuid.UUID
    change: str
    hypothesis: str
    audience: str
    platform: Platform
    planned_start: date | None
    primary_metric_id: uuid.UUID | None
    author_id: uuid.UUID | None
    reviewer_id: uuid.UUID | None
    # Взята ли проверка: пока нет, автор может отозвать тест (S8b).
    review_taken_at: datetime | None
    waiting_days: int
    can_edit: bool
    # Чего нет в форме: без этого тест не отправить на проверку.
    missing_form: list[str]
    missing_answers: list[str]
    plan: PlanVersionOut | None
    plan_versions: int


# --- проверка дизайна (S8b, S9, S9b) --------------------------------------------------------


class SubmitIn(BaseModel):
    """«Отправить аналитику» (S8b). Без `reviewer_id` — в пул команды."""

    reviewer_id: uuid.UUID | None = None
    comment: str = Text


class ReviewEditIn(BaseModel):
    """Правка аналитика. `version_id` — версия на экране: правят то, что видели."""

    version_id: uuid.UUID
    fields: dict[str, Any] = Field(default_factory=dict)
    answers: dict[str, Any] = Field(default_factory=dict)


class ApproveIn(BaseModel):
    version_id: uuid.UUID
    comment: str = Text


class ReturnIn(BaseModel):
    version_id: uuid.UUID
    # Пустой комментарий отклоняет сервис: там же, где остальные правила возврата.
    comment: str = Text
    field_refs: list[str] = Field(default_factory=list, max_length=50)


class ChangeOut(BaseModel):
    """«Поле — было — стало» (S9b-3)."""

    group: str
    field: str
    before: Any = None
    after: Any = None


class PlanEditOut(BaseModel):
    test: TestOut
    changes: list[ChangeOut]


class AttentionOut(BaseModel):
    """«На что обратить внимание» (R2): текст по коду составляет экран."""

    code: str
    level: str
    details: dict[str, Any]


class ApprovalOut(BaseModel):
    id: uuid.UUID
    kind: str
    decision: str
    reviewer_id: uuid.UUID
    plan_version_id: uuid.UUID
    comment: str
    field_refs: list[str]
    # У вывода — прогон, числа которого подписаны.
    analysis_run_id: uuid.UUID | None = None
    created_at: datetime


class ReviewerOut(BaseModel):
    """Кому можно отправить (S8b): одобряющий команды и его текущая загрузка."""

    user_id: uuid.UUID
    open_reviews: int


class ReviewOut(BaseModel):
    reviewer_id: uuid.UUID | None
    taken_at: datetime | None
    comment: str
    reviewers: list[ReviewerOut]
    fixed_reviewer_id: uuid.UUID | None
    # Что может тот, кто спрашивает: экран не повторяет правила 15.4.
    can_take: bool
    can_decide: bool
    attention: list[AttentionOut]
    approvals: list[ApprovalOut]


class BaselineIn(BaseModel):
    """SQL базовых значений (R4). Без периода — последние 28 дней."""

    sql: str = Field(max_length=100_000)
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    experiment: str = Field(default="", max_length=200)
    exposure: str = Field(default="", max_length=200)


class BaselineRunOut(BaseModel):
    id: uuid.UUID
    status: QueryStatus
    source: str
    # Текст с `{start}` и `{end}`, как его писал человек: его можно править.
    sql: str
    params: dict[str, Any]
    estimate_rows: int | None
    estimate_bytes: int | None
    estimate_cost: float | None
    over_limit: bool
    result_rows: int | None
    result_aggregates: dict[str, Any]
    # Что попадёт в план по «Применить»; null — применять нечего.
    plan_fields: dict[str, Any] | None
    elapsed_ms: int | None
    error_code: str
    # Текст причины на языке пользователя: код — для ветвления, текст — для экрана.
    error_message: str = ""
    created_at: datetime
    finished_at: datetime | None


class VariantCountOut(BaseModel):
    variant: str
    units: int
    crossed: int


class AssignmentCheckOut(BaseModel):
    """«Проверить назначения»: запрос собирает код, наружу — числа и выводы кода."""

    id: uuid.UUID
    status: QueryStatus
    sql: str
    estimate_rows: int | None
    estimate_bytes: int | None
    over_limit: bool
    variants: list[VariantCountOut]
    units: int | None
    crossed: int | None
    # Сколько значений у каждой колонки сегмента.
    segments: dict[str, int]
    first_at: str | None
    last_at: str | None
    # no_assignments, control_missing, variants_mismatch, too_many_variants,
    # units_in_several_variants — текст по коду строит экран.
    findings: list[str]
    error_code: str
    # Текст причины на языке пользователя: код — для ветвления, текст — для экрана.
    error_message: str = ""
    created_at: datetime
    finished_at: datetime | None


class BaselineApplyIn(BaseModel):
    version_id: uuid.UUID


class BaselineSaveIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    when_to_use: str = Text


class SavedExampleOut(BaseModel):
    example_id: uuid.UUID
    status: str


def validate_form(form: dict[str, Any]) -> TestIn:
    """Проверить форму, которую правит ассистент: ошибка — отказ с именем поля."""
    from pydantic import ValidationError

    from verdict.core.errors import ConflictError

    try:
        return TestIn.model_validate(form)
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


# --- запуск, изменение плана, остановка (S10, S10b) -------------------------------------------


class LaunchIn(BaseModel):
    """«Отметить запуск». `planned_stop` — только для плана без срока."""

    started_on: date
    planned_stop: date | None = None


class PlannedStartIn(BaseModel):
    planned_start: date
    # Пустую причину отклоняет сервис — здесь и ниже: там же, где остальные правила.
    reason: str = Text


class ChangePreviewIn(BaseModel):
    version_id: uuid.UUID
    fields: dict[str, Any] = Field(default_factory=dict)
    answers: dict[str, Any] = Field(default_factory=dict)


class ChangeRequestIn(ChangePreviewIn):
    reason: str = Text


class ChangeDecisionIn(BaseModel):
    comment: str = Text


class StopIn(BaseModel):
    reason: StopReason
    details: str = Text


class ChangePreviewOut(BaseModel):
    diff: list[ChangeOut]
    planned_stop: date | None
    needs_approval: bool


class ChangeRequestOut(BaseModel):
    """Просьба изменить план: что, почему, чем кончилось."""

    id: uuid.UUID
    status: PlanChangeStatus
    reason: str
    requested_by: uuid.UUID
    base_number: int
    number: int
    version_id: uuid.UUID
    # Дата остановки, если одобрят; у закрытой просьбы — пусто.
    planned_stop: date | None
    diff: list[ChangeOut]
    created_at: datetime
    closed_at: datetime | None


class RunOut(BaseModel):
    """Экран S10. Даты — сутки по поясу компании."""

    timezone: str
    today: date
    planned_start: date | None
    started_on: date | None
    planned_stop: date | None
    # Срок действующего плана; пусто — дату остановки назовут при запуске.
    duration_days: int | None
    stopped_at: datetime | None
    stop_reason: StopReason | None
    stop_details: str
    # Дата остановки прошла, тест держит нерассмотренная просьба.
    decision_overdue: bool
    can_manage: bool
    can_decide: bool
    can_withdraw: bool
    changes: list[ChangeRequestOut]


# --- задача на разработку (S16) ---------------------------------------------------------------


class DevTaskIn(BaseModel):
    """Правка задачи: пусто — раздел не трогали. `revision` — что было на экране."""

    revision: int = Field(ge=0)
    flag_key: str | None = Field(default=None, max_length=100)
    summary: str | None = Field(default=None, max_length=8000)
    logging: str | None = Field(default=None, max_length=8000)
    acceptance: str | None = Field(default=None, max_length=8000)


class DevTaskParameters(BaseModel):
    """Из действующего плана; в задаче их не правят."""

    platform: Platform
    variants: int
    shares: list[float]
    randomization_unit: str | None
    audience: str
    exclusions: str
    duration_days: int | None
    planned_start: date | None
    plan_version: int


class DevTaskOut(BaseModel):
    # 0 — задачи ещё нет, разделы пустые.
    revision: int
    flag_key: str
    summary: str
    logging: str
    acceptance: str
    parameters: DevTaskParameters | None
    outdated: bool
    can_edit: bool
    updated_by: uuid.UUID | None
    updated_at: datetime | None
