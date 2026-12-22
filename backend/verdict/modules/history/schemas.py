"""Ответ истории тестов (S16-h)."""

from __future__ import annotations

import uuid
from datetime import datetime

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
