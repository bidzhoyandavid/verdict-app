"""Ответ истории тестов (S16-h)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from verdict.modules.tests.models import DecisionKind


class EffectOut(BaseModel):
    """Эффект на главную метрику в анализе, по которому решали: вариант вердикта."""

    variant: str
    absolute_diff: float | None
    relative_lift: float | None
    ci_low: float | None
    ci_high: float | None
    significant: bool | None


class HistoryRowOut(BaseModel):
    test_id: uuid.UUID
    code: str | None
    name: str
    team_id: uuid.UUID
    primary_metric_id: uuid.UUID | None
    decision: DecisionKind
    reason: str
    decided_at: datetime
    # Код вердикта анализа (`ship`, `no_effect`…): экран переводит его словами.
    verdict: str | None
    effect: EffectOut | None


class HistorySummaryOut(BaseModel):
    """Сводка по выбранной метрике: сколько тестов, сколько выкатили и типичный
    относительный эффект выкаченных (медиана — устойчива к одному громкому тесту)."""

    metric_id: uuid.UUID
    tests: int
    shipped: int
    typical_lift: float | None


class HistoryOut(BaseModel):
    rows: list[HistoryRowOut]
    summary: HistorySummaryOut | None


class TimelineQueryOut(BaseModel):
    """Выполненный запрос прогона: SQL — тот, что ушёл в хранилище (шаблон, без значений)."""

    id: uuid.UUID
    status: str
    sql: str


class TimelineEventOut(BaseModel):
    """Событие полной истории теста (H1, S17). Поля — по виду события, прочие пусты."""

    # id записи-источника (версии, одобрения, прогона, решения).
    id: uuid.UUID
    kind: Literal["plan_version", "approval", "analysis", "decision"]
    at: datetime
    actor_id: uuid.UUID | None
    # Номер версии плана: у версии — её, у одобрения — той, под которой подписались.
    plan_version: int | None = None
    # Одобрение: что (`design`, `conclusion`, `plan_change`), чем кончилось, комментарий.
    approval_kind: str | None = None
    approval_decision: str | None = None
    comment: str = ""
    # Прогон: анализ по плану или проверка из чата отчёта (тогда `request` — просьба).
    run_id: uuid.UUID | None = None
    purpose: str | None = None
    status: str | None = None
    verdict: str | None = None
    request: str = ""
    queries: list[TimelineQueryOut] = []
    # Решение команды и его обоснование.
    decision: DecisionKind | None = None
    reason: str = ""
