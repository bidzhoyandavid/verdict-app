"""Проверки по просьбе в чате отчёта (S12; этап 8, шаг 3).

Человек спрашивает «а без Казахстана?» или «а без первых трёх дней?» — строк
данных у нас нет, поэтому ответ считает новый прогон: тот же план, те же
подтверждённые отклонения анализа и одна-две вариации из закрытого списка
(окно, исключить значения среза, выбросы, ещё один срез). Считает тот же
конвейер, что и анализ.

Проверка не заменяет метод плана и вывода не даёт: статус теста не меняется,
отчёт и вывод по-прежнему по анализу, а проверка показана рядом с пометкой.
Поэтому подтверждения аналитика она не ждёт — правка SQL (единственное, что
меняет определение метрики) в проверку не входит. Лимиты стоимости — как у
любого запроса (15.1): дорогой запрос проверку не запускает.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import AppError, ConflictError, register_messages
from verdict.modules.analysis import deviations, service
from verdict.modules.analysis.models import (
    AnalysisPurpose,
    AnalysisRun,
    AnalysisSource,
    AnalysisStatus,
)
from verdict.modules.audit import service as audit
from verdict.modules.files import service as files
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import TestStatus

register_messages(
    {
        "check_not_in_review": {
            "ru": "Проверки по отчёту — пока вывод на проверке.",
            "en": "Report checks run while the conclusion is in review.",
        },
        "check_no_analysis": {
            "ru": "Проверять нечего: готового анализа нет.",
            "en": "Nothing to check: there is no finished analysis.",
        },
        "check_empty": {
            "ru": "Проверка — это хотя бы одна вариация расчёта.",
            "en": "A check needs at least one variation of the calculation.",
        },
        "check_sql_edit": {
            "ru": "Правка SQL меняет определение метрики: это не проверка, а новый анализ.",
            "en": "Editing the SQL redefines the metric: that is a new analysis, not a check.",
        },
        "check_in_progress": {
            "ru": "Предыдущая проверка ещё считается.",
            "en": "The previous check is still running.",
        },
    }
)

# Что проверка может поменять: всё, кроме определения метрики.
CHECK_TYPES = frozenset({"window", "exclude_segment_values", "outliers", "add_segment"})
MAX_VARIATIONS = 5


async def start_check(
    session: AsyncSession,
    *,
    settings: Settings,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    variations: list[dict[str, Any]],
    request: str,
) -> AnalysisRun:
    """Завести проверку и поставить в очередь. Дорогой запрос — отказ, а не ожидание:
    висящая проверка держала бы тест (живой прогон у теста один)."""
    test = await tests.lock_test(session, company_id=company_id, test_id=test_id)
    if TestStatus(test.status) is not TestStatus.CONCLUSION_REVIEW:
        raise ConflictError("check_not_in_review")
    parent = await latest_analysis(session, company_id=company_id, test_id=test_id)
    if parent is None:
        raise ConflictError("check_no_analysis")
    if not variations:
        raise ConflictError("check_empty")
    if len(variations) > MAX_VARIATIONS:
        raise ConflictError("deviation_invalid", {"max": MAX_VARIATIONS})
    found = deviations.parse(variations)
    if any(item.type not in CHECK_TYPES for item in found):
        raise ConflictError("check_sql_edit")

    version = await service.plan_version(session, run=parent)
    plan = dict(version.plan or {})
    file_segments: dict[str, str] | None = None
    if parent.dataset_id is not None:
        dataset = await files.get(
            session, company_id=company_id, test_id=test_id, dataset_id=parent.dataset_id
        )
        file_segments = dict((dataset.column_map or {}).get("segments") or {})
    test_period = await service.period(session, test=test)
    # Вместе с отклонениями анализа: проверка отвечает «что, если ещё и так».
    combined = deviations.stored(parent.deviations) + found
    deviations.check(
        combined,
        plan=plan,
        analysis=version.analysis or {},
        from_file=parent.source == AnalysisSource.FILE,
        file_segments=file_segments,
        period=test_period,
    )
    added = [
        {
            **item.model_dump(mode="json"),
            "check": True,
            "impact": deviations.impact(
                item,
                period=test_period,
                estimate=dict(version.estimate or {}),
                baseline_std=plan.get("baseline_std"),
            ),
        }
        for item in found
    ]

    run = AnalysisRun(
        company_id=company_id,
        test_id=test_id,
        purpose=AnalysisPurpose.CHECK,
        parent_run_id=parent.id,
        request=request[:2000],
        plan_version_id=parent.plan_version_id,
        source=parent.source,
        dataset_id=parent.dataset_id,
        status=AnalysisStatus.DRAFT,
        deviations=[*parent.deviations, *added],
        # Отклонения анализа подтверждены там же, где и он: подпись переносится.
        confirmed_by=parent.confirmed_by,
        confirmed_at=parent.confirmed_at,
        created_by=actor_id,
    )
    session.add(run)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as error:
        raise ConflictError("check_in_progress") from error

    run.queries = await service._metric_queries(
        session, settings=settings, test=test, version=version, run=run
    )
    try:
        await service._require_queries_ready(session, run=run)
    except AppError:
        run.status = AnalysisStatus.CANCELLED
        run.finished_at = datetime.now(UTC)
        await session.flush()
        raise
    run.status = AnalysisStatus.QUEUED
    await session.flush()
    audit.record(
        session,
        action="analysis.check.queued",
        object_type=service.OBJECT_TYPE,
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"parent_run_id": str(parent.id), "variations": [item["type"] for item in added]},
    )
    return run


async def latest_analysis(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> AnalysisRun | None:
    """Анализ, по которому сейчас вывод: последний готовый."""
    for run in await service.list_runs(session, company_id=company_id, test_id=test_id):
        if run.status == AnalysisStatus.DONE:
            return run
    return None


async def list_checks(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, parent_run_id: uuid.UUID
) -> list[AnalysisRun]:
    """Проверки одного анализа, сверху последняя."""
    return [
        run
        for run in await service.list_runs(
            session, company_id=company_id, test_id=test_id, purpose=AnalysisPurpose.CHECK
        )
        if run.parent_run_id == parent_run_id
    ]


def variations(run: AnalysisRun) -> list[dict[str, Any]]:
    """Вариации проверки — без отклонений анализа, которые она унаследовала."""
    return [
        {key: value for key, value in item.items() if key not in {"check", "sql_before"}}
        for item in run.deviations
        if item.get("check")
    ]
