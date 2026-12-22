"""Выполнение прогона анализа в воркере (этап 7, шаг 4: данные).

Здесь — получение данных: запросы по плану к хранилищу или чтение файла, в
одном виде (`data.py`). Шаги конвейера (пропуски, деление групп, выбросы,
расчёт, сегменты, вердикт) добавляет шаг 5 поверх этих таблиц.

Ход прогона пишется шагами (`steps`): экран S11 показывает их, пока идёт
расчёт (F9). Строки данных в шаги не попадают — только числа.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import AppError, register_messages
from verdict.modules.analysis import data, deviations, pipeline, query, service, steps
from verdict.modules.analysis.models import (
    AnalysisPurpose,
    AnalysisRun,
    AnalysisSource,
    AnalysisStatus,
)
from verdict.modules.files import service as files
from verdict.modules.files import storage
from verdict.modules.warehouse import runner

register_messages(
    {
        "analysis_rows_limit": {
            "ru": "Строк больше, чем лимит строк анализа компании: данные неполные.",
            "en": "There are more rows than the company's analysis row limit: data is incomplete.",
        },
        "analysis_query_failed": {
            "ru": "Запрос анализа не выполнился.",
            "en": "An analysis query failed.",
        },
    }
)


# Расчёт после данных: по умолчанию — конвейер по плану; тесты шага данных
# подставляют свой, чтобы проверять получение данных отдельно.
Pipeline = Callable[[AsyncSession, AnalysisRun, dict[str, pd.DataFrame]], Any]


async def execute(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    settings: Settings,
    compute: Pipeline | None = pipeline.compute,
) -> AnalysisRun:
    run = await service.get_run_any_company(session, run_id=run_id)
    if run.status != AnalysisStatus.QUEUED:
        return run
    run.status = AnalysisStatus.RUNNING
    run.started_at = datetime.now(UTC)
    await session.flush()

    try:
        frames = await _fetch(session, run=run, settings=settings)
        if compute is not None:
            await compute(session, run, frames)
    except AppError as error:
        steps.fail_running(run)
        run.status = AnalysisStatus.FAILED
        run.error_code = error.code
        run.error_detail = str(error.details)[:2000]
        run.finished_at = datetime.now(UTC)
        await session.flush()
        return run

    if run.purpose == AnalysisPurpose.CHECK and run.status == AnalysisStatus.WAITING_ANSWER:
        # Проверка вывода не даёт, ответ на её вопросы ничего не решает: вопросы
        # остаются фактами рядом с числами, а не ожиданием человека.
        run.status = AnalysisStatus.RUNNING
    if run.status == AnalysisStatus.RUNNING:
        run.status = AnalysisStatus.DONE
        run.finished_at = datetime.now(UTC)
        await session.flush()
        await service.finish(session, run=run, actor_id=None)
    await session.flush()
    return run


async def _fetch(
    session: AsyncSession, *, run: AnalysisRun, settings: Settings
) -> dict[str, pd.DataFrame]:
    """Шаг «данные получены»: таблица на метрику и числа о ней."""
    steps.record(run, "data", steps.StepStatus.RUNNING)
    await session.flush()
    if run.source == AnalysisSource.FILE:
        frames = await _from_file(session, run=run, settings=settings)
    else:
        frames = await _from_warehouse(session, run=run, settings=settings)
    steps.record(
        run,
        "data",
        steps.StepStatus.DONE,
        {metric_id: describe(frame) for metric_id, frame in frames.items()},
    )
    await session.flush()
    return frames


async def _from_warehouse(
    session: AsyncSession, *, run: AnalysisRun, settings: Settings
) -> dict[str, pd.DataFrame]:
    frames: dict[str, pd.DataFrame] = {}
    for item in run.queries:
        query_run_id = item.get("query_run_id")
        if not query_run_id:
            continue
        executed = await runner.execute(session, run_id=uuid.UUID(query_run_id), settings=settings)
        if executed.result is None:
            raise AppError("analysis_query_failed", {"code": executed.run.error_code})
        # Обрезанный ответ — не «чуть меньше данных», а другой тест: часть единиц
        # одной из групп пропала. Считать по нему нельзя.
        if executed.result.truncated:
            raise AppError("analysis_rows_limit", {"rows": len(executed.result.rows)})
        frames[item["metric_id"]] = data.from_result(executed.result)
    return frames


async def _from_file(
    session: AsyncSession, *, run: AnalysisRun, settings: Settings
) -> dict[str, pd.DataFrame]:
    if run.dataset_id is None:  # держит CHECK file_has_dataset; здесь — для типов
        raise AppError("analysis_needs_dataset")
    dataset = await files.get(
        session, company_id=run.company_id, test_id=run.test_id, dataset_id=run.dataset_id
    )
    version = await service.plan_version(session, run=run)
    return data.from_file(
        storage.path_of(settings, dataset.storage_key),
        file_format=dataset.file_format,
        column_map=dataset.column_map,
        metrics=[item for item in run.queries if not item.get("skipped")],
        segments=deviations.segments(version.plan or {}, deviations.stored(run.deviations)),
    )


def describe(frame: pd.DataFrame) -> dict[str, Any]:
    """Числа о таблице метрики для хода анализа: без единиц и значений."""
    measures = [column for column in ("value", "numerator", "denominator") if column in frame]
    if query.DAY in frame and measures:
        # Строки по дням: по строке на единицу, со значением, если оно было хоть в один день.
        frame = frame.sort_values(measures[0], na_position="last").drop_duplicates(query.UNIT)
    filled = int(frame[measures[0]].notna().sum()) if measures and len(frame) else 0
    return {
        "units": len(frame),
        "units_with_value": filled,
        "variants": {
            str(name): int(count)
            for name, count in frame[query.VARIANT].value_counts(dropna=False).items()
        }
        if len(frame)
        else {},
        "units_in_several_variants": int((frame[query.SEEN] > 1).sum()) if len(frame) else 0,
    }
