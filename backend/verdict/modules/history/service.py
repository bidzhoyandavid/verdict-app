"""История тестов (S16-h, N5): что проверяли, что вышло и что решили.

Тесты и решения — из модуля тестов, эффект — из результатов анализа, по
которому решали: числа те же, что видела команда, ничего не пересчитывается.
"""

from __future__ import annotations

import statistics
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.modules.analysis import service as analysis
from verdict.modules.history.schemas import (
    EffectOut,
    HistoryOut,
    HistoryRowOut,
    HistorySummaryOut,
)
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import DecisionKind


@dataclass(frozen=True)
class Filters:
    search: str | None = None
    metric_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    decision: DecisionKind | None = None
    # Период — по дате решения, в поясе компании; конец включается.
    date_from: date | None = None
    date_to: date | None = None


async def history(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    team_ids: Sequence[uuid.UUID] | None,
    zone: ZoneInfo,
    filters: Filters,
) -> HistoryOut:
    if filters.team_id is not None:
        # Фильтр сужает видимое, а не расширяет: чужая команда — пустая история.
        team_ids = [filters.team_id] if team_ids is None or filters.team_id in team_ids else []
    found = await tests.decided_tests(
        session,
        company_id=company_id,
        team_ids=team_ids,
        search=filters.search,
        metric_id=filters.metric_id,
        kind=filters.decision,
        since=_start_of(filters.date_from, zone),
        before=_start_of(filters.date_to + timedelta(days=1), zone) if filters.date_to else None,
    )
    results = await analysis.results_of(
        session, company_id=company_id, run_ids={decision.analysis_run_id for _, decision in found}
    )
    rows = [
        HistoryRowOut(
            test_id=test.id,
            code=test.code,
            name=test.name,
            team_id=test.team_id,
            primary_metric_id=test.primary_metric_id,
            decision=DecisionKind(decision.kind),
            reason=decision.reason,
            decided_at=decision.created_at,
            verdict=_verdict(results.get(decision.analysis_run_id)),
            effect=_effect(results.get(decision.analysis_run_id)),
        )
        for test, decision in found
    ]
    summary = _summary(filters.metric_id, rows) if filters.metric_id else None
    return HistoryOut(rows=rows, summary=summary)


def _start_of(day: date | None, zone: ZoneInfo) -> datetime | None:
    return datetime.combine(day, time.min, tzinfo=zone) if day else None


def _verdict(results: dict[str, Any] | None) -> str | None:
    code = ((results or {}).get("verdict") or {}).get("code")
    return str(code) if code else None


def _effect(results: dict[str, Any] | None) -> EffectOut | None:
    """Эффект главной метрики для варианта вердикта; нет варианта — первый."""
    if not results:
        return None
    primary = next(
        (item for item in results.get("metrics") or () if item.get("role") == "primary"), None
    )
    rows = (primary or {}).get("comparisons") or []
    if not rows:
        return None
    variant = (results.get("verdict") or {}).get("variant")
    row = next((item for item in rows if item.get("variant") == variant), rows[0])
    return EffectOut(
        variant=str(row.get("variant")),
        absolute_diff=row.get("absolute_diff"),
        relative_lift=row.get("relative_lift"),
        ci_low=row.get("ci_low"),
        ci_high=row.get("ci_high"),
        significant=row.get("significant"),
    )


def _summary(metric_id: uuid.UUID, rows: list[HistoryRowOut]) -> HistorySummaryOut:
    shipped = [row for row in rows if row.decision is DecisionKind.SHIP]
    lifts = [
        row.effect.relative_lift
        for row in shipped
        if row.effect is not None and row.effect.relative_lift is not None
    ]
    return HistorySummaryOut(
        metric_id=metric_id,
        tests=len(rows),
        shipped=len(shipped),
        typical_lift=statistics.median(lifts) if lifts else None,
    )
