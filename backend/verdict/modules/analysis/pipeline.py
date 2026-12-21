"""Конвейер анализа в воркере: план из замороженной версии, расчёт `domain.run`.

Здесь — только сбор входа из базы (версия плана, направления метрик, досрочная
остановка) и запись результата в прогон. Считает `analysis/domain`.
"""

from __future__ import annotations

import uuid
from typing import Any

import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import AppError, NotFoundError, register_messages
from verdict.modules.analysis import deviations, service
from verdict.modules.analysis.domain import checks
from verdict.modules.analysis.domain.run import Plan, run
from verdict.modules.analysis.models import AnalysisRun, AnalysisStatus
from verdict.modules.analysis.steps import StepStatus, record
from verdict.modules.catalog import service as catalog
from verdict.modules.tests import service as tests

register_messages(
    {
        "analysis_control_missing": {
            "ru": "В данных нет контрольного варианта из плана.",
            "en": "The data has no control variant named in the plan.",
        },
        "analysis_one_variant": {
            "ru": "В данных только один вариант: сравнивать не с чем.",
            "en": "The data has a single variant: there is nothing to compare.",
        },
        "analysis_no_primary_data": {
            "ru": "Нет данных главной метрики.",
            "en": "There is no data for the primary metric.",
        },
    }
)


async def compute(
    session: AsyncSession, analysis_run: AnalysisRun, frames: dict[str, pd.DataFrame]
) -> None:
    """Расчёт по плану; вопросы — ожидание ответа, без вопросов прогон готов."""
    version = await service.plan_version(session, run=analysis_run)
    test = await tests.get_test(
        session, company_id=analysis_run.company_id, test_id=analysis_run.test_id
    )
    plan_fields = version.plan or {}
    estimate = version.estimate or {}
    steps: list[tuple[str, dict[str, Any]]] = []
    try:
        outcome = run(
            frames,
            Plan(
                analysis=version.analysis or {},
                control=str(plan_fields.get("control_variant") or ""),
                # Добавленные отклонением срезы — после срезов плана: так их строит запрос.
                segments=deviations.segments(
                    plan_fields, deviations.stored(analysis_run.deviations)
                ),
                shares=tuple(float(share) for share in estimate.get("shares") or ()),
                planned_per_group=estimate.get("sample_per_group"),
                directions=await _directions(session, analysis_run, version.analysis or {}),
                stopped_early=test.stop_reason is not None,
                instructions=list(analysis_run.deviations),
            ),
            lambda name, details: steps.append((name, details)),
        )
    except checks.DataProblem as problem:
        raise AppError(problem.code, problem.details) from problem

    for name, details in steps:
        record(analysis_run, name, StepStatus.DONE, details)
    analysis_run.results = outcome.results
    analysis_run.questions = outcome.questions
    if outcome.questions:
        analysis_run.status = AnalysisStatus.WAITING_ANSWER
    await session.flush()


async def _directions(
    session: AsyncSession, analysis_run: AnalysisRun, analysis: dict[str, Any]
) -> dict[str, str]:
    """Направление метрики — из каталога: в замороженный план оно не входит."""
    directions: dict[str, str] = {}
    for metric in analysis.get("metrics") or ():
        try:
            found = await catalog.get_metric(
                session,
                company_id=analysis_run.company_id,
                metric_id=uuid.UUID(metric["metric_id"]),
            )
        except NotFoundError:
            continue
        directions[metric["metric_id"]] = str(found.direction)
    return directions
