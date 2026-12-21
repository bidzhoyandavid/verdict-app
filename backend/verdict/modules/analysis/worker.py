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
from verdict.modules.analysis import data, query, service
from verdict.modules.analysis.models import AnalysisRun, AnalysisSource, AnalysisStatus
from verdict.modules.files import service as files
from verdict.modules.files import storage
from verdict.modules.tests import service as tests
from verdict.modules.warehouse import runner

register_messages(
    {
        "analysis_rows_limit": {
            "ru": "Единиц больше, чем лимит строк анализа компании: данные неполные.",
            "en": "There are more units than the company's analysis row limit: data is incomplete.",
        },
        "analysis_query_failed": {
            "ru": "Запрос анализа не выполнился.",
            "en": "An analysis query failed.",
        },
    }
)


class StepStatus:
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


# Конвейер шага 5 подставляет сюда свой расчёт; без него прогон заканчивается
# на данных — так шаг 4 проверяется отдельно.
Pipeline = Callable[[AsyncSession, AnalysisRun, dict[str, pd.DataFrame]], Any]


async def execute(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    settings: Settings,
    pipeline: Pipeline | None = None,
) -> AnalysisRun:
    run = await service.get_run_any_company(session, run_id=run_id)
    if run.status != AnalysisStatus.QUEUED:
        return run
    run.status = AnalysisStatus.RUNNING
    run.started_at = datetime.now(UTC)
    await session.flush()

    try:
        frames = await _fetch(session, run=run, settings=settings)
        if pipeline is not None:
            await pipeline(session, run, frames)
    except AppError as error:
        _fail_step(run)
        run.status = AnalysisStatus.FAILED
        run.error_code = error.code
        run.error_detail = str(error.details)[:2000]
        run.finished_at = datetime.now(UTC)
        await session.flush()
        return run

    if run.status == AnalysisStatus.RUNNING:
        run.status = AnalysisStatus.DONE
        run.finished_at = datetime.now(UTC)
    await session.flush()
    return run


async def _fetch(
    session: AsyncSession, *, run: AnalysisRun, settings: Settings
) -> dict[str, pd.DataFrame]:
    """Шаг «данные получены»: таблица на метрику и числа о ней."""
    _step(run, "data", StepStatus.RUNNING)
    await session.flush()
    if run.source == AnalysisSource.FILE:
        frames = await _from_file(session, run=run, settings=settings)
    else:
        frames = await _from_warehouse(session, run=run, settings=settings)
    _step(
        run,
        "data",
        StepStatus.DONE,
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
    version = await _version(session, run=run)
    return data.from_file(
        storage.path_of(settings, dataset.storage_key),
        file_format=dataset.file_format,
        column_map=dataset.column_map,
        metrics=[item for item in run.queries if not item.get("skipped")],
        segments=list((version.plan or {}).get("segment_columns") or ()),
    )


async def _version(session: AsyncSession, *, run: AnalysisRun) -> Any:
    for version in await tests.list_plan_versions(
        session, company_id=run.company_id, test_id=run.test_id
    ):
        if version.id == run.plan_version_id:
            return version
    raise AppError("analysis_not_due")


def describe(frame: pd.DataFrame) -> dict[str, Any]:
    """Числа о таблице метрики для хода анализа: без единиц и значений."""
    measures = [column for column in ("value", "numerator", "denominator") if column in frame]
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


def _step(run: AnalysisRun, name: str, status: str, details: dict[str, Any] | None = None) -> None:
    """Записать шаг заново списком: JSONB меняется присваиванием, не мутацией."""
    steps = [step for step in run.steps if step["name"] != name]
    steps.append({"name": name, "status": status, "details": details or {}})
    run.steps = steps


def _fail_step(run: AnalysisRun) -> None:
    run.steps = [
        {**step, "status": StepStatus.FAILED} if step["status"] == StepStatus.RUNNING else step
        for step in run.steps
    ]
