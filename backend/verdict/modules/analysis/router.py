"""API анализа: /api/v1/tests/{id}/analysis и /datasets (S11a, S11; этап 7).

Права роли — зависимостями (раздел 16): начать и запустить строго по плану —
все роли, подтвердить отклонения — аналитик, подтвердить дорогой запрос —
владелец или аналитик. «Тот, кто одобрил план» и видимость теста проверяют
сервис и `visible_test`.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile, status

from verdict.core.errors import ConflictError, error_text
from verdict.modules.analysis import service, tasks
from verdict.modules.analysis.models import AnalysisRun, AnalysisStatus
from verdict.modules.analysis.schemas import (
    AnalysisIn,
    AnalysisMetricOut,
    AnalysisQueryOut,
    AnalysisRunOut,
    AnswersIn,
    ColumnMapIn,
    DatasetOut,
    DeviationsIn,
)
from verdict.modules.auth.deps import AppSettings, DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.files import service as files
from verdict.modules.files.models import Dataset
from verdict.modules.notify import service as notify
from verdict.modules.org.deps import requires
from verdict.modules.org.permissions import Permission, can
from verdict.modules.tests import review
from verdict.modules.tests import service as tests
from verdict.modules.tests.deps import ViewTests, VisibleTest, visible_test
from verdict.modules.tests.models import TestStatus
from verdict.modules.warehouse import runner
from verdict.modules.warehouse.models import QueryRun, QueryStatus

router = APIRouter(
    prefix="/tests/{test_id}", tags=["analysis"], dependencies=[Depends(visible_test)]
)

RunAnalysis = Annotated[Principal, Depends(requires(Permission.RUN_ANALYSIS))]
ConfirmDeviations = Annotated[Principal, Depends(requires(Permission.CONFIRM_DEVIATIONS))]
ConfirmCost = Annotated[Principal, Depends(requires(Permission.CONFIRM_QUERY_COST))]

CHUNK = 1024 * 1024


@router.post("/analysis", response_model=AnalysisRunOut, status_code=status.HTTP_201_CREATED)
async def start_analysis(
    test_id: uuid.UUID,
    payload: AnalysisIn,
    session: DbSession,
    principal: RunAnalysis,
    settings: AppSettings,
) -> AnalysisRunOut:
    """«Начать анализ» (S11a): черновик прогона и запросы по плану с оценкой."""
    run = await service.start(
        session,
        settings=settings,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        source=payload.source,
        dataset_id=payload.dataset_id,
    )
    await session.commit()
    return await _run_out(session, principal, run)


@router.get("/analysis", response_model=list[AnalysisRunOut])
async def list_analysis(
    test_id: uuid.UUID, session: DbSession, principal: ViewTests
) -> list[AnalysisRunOut]:
    runs = await service.list_runs(session, company_id=principal.user.company_id, test_id=test_id)
    return [await _run_out(session, principal, run) for run in runs]


@router.get("/analysis/{run_id}", response_model=AnalysisRunOut)
async def get_analysis(
    test_id: uuid.UUID, run_id: uuid.UUID, session: DbSession, principal: ViewTests
) -> AnalysisRunOut:
    """Ход анализа (S11): шаги и числа; экран опрашивает, пока прогон идёт."""
    run = await service.get_run(
        session, company_id=principal.user.company_id, test_id=test_id, run_id=run_id
    )
    return await _run_out(session, principal, run)


@router.post("/analysis/{run_id}/launch", response_model=AnalysisRunOut)
async def launch_analysis(
    test_id: uuid.UUID, run_id: uuid.UUID, session: DbSession, principal: RunAnalysis
) -> AnalysisRunOut:
    """«Запустить строго по плану»; с отклонениями — на подтверждение аналитику."""
    run = await service.launch(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
    )
    await session.commit()
    await notify.deliver_queued(session)
    if run.status == AnalysisStatus.QUEUED:
        await tasks.run_later(run.id)
    return await _run_out(session, principal, run)


@router.post("/analysis/{run_id}/confirm", response_model=AnalysisRunOut)
async def confirm_analysis(
    test_id: uuid.UUID, run_id: uuid.UUID, session: DbSession, principal: ConfirmDeviations
) -> AnalysisRunOut:
    """«Подтвердить SQL и запустить» (15.5): только аналитик, одобривший план."""
    run = await service.confirm(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
    )
    await session.commit()
    await tasks.run_later(run.id)
    return await _run_out(session, principal, run)


@router.post("/analysis/{run_id}/cancel", response_model=AnalysisRunOut)
async def cancel_analysis(
    test_id: uuid.UUID, run_id: uuid.UUID, session: DbSession, principal: RunAnalysis
) -> AnalysisRunOut:
    run = await service.cancel(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
    )
    await session.commit()
    return await _run_out(session, principal, run)


@router.put("/analysis/{run_id}/deviations", response_model=AnalysisRunOut)
async def set_deviations(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: DeviationsIn,
    session: DbSession,
    principal: RunAnalysis,
    settings: AppSettings,
) -> AnalysisRunOut:
    """Отклонения черновика (S11a) — список целиком. Задать их может каждый, кто
    запускает анализ; выполнятся они только после подтверждения подписавшего."""
    run = await service.set_deviations(
        session,
        settings=settings,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
        items=payload.deviations,
    )
    await session.commit()
    return await _run_out(session, principal, run)


@router.post("/analysis/{run_id}/answers", response_model=AnalysisRunOut)
async def answer_analysis(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: AnswersIn,
    session: DbSession,
    principal: RunAnalysis,
) -> AnalysisRunOut:
    """Ответ на вопрос конвейера (S11): данные разошлись с планом — продолжить или нет."""
    run = await service.answer(
        session,
        company_id=principal.user.company_id,
        actor_id=principal.user.id,
        test_id=test_id,
        run_id=run_id,
        answers=payload.answers,
    )
    await session.commit()
    await notify.deliver_queued(session)
    return await _run_out(session, principal, run)


@router.post("/analysis/{run_id}/queries/{query_run_id}/confirm", response_model=AnalysisRunOut)
async def confirm_analysis_query(
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    query_run_id: uuid.UUID,
    session: DbSession,
    principal: ConfirmCost,
) -> AnalysisRunOut:
    """«Подтверждаю» для запроса анализа выше лимита (15.1)."""
    run = await service.get_run(
        session, company_id=principal.user.company_id, test_id=test_id, run_id=run_id
    )
    if str(query_run_id) not in {item.get("query_run_id") for item in run.queries}:
        raise ConflictError("analysis_not_draft")
    await runner.confirm(
        session,
        company_id=principal.user.company_id,
        confirmed_by=principal.user.id,
        run_id=query_run_id,
    )
    await session.commit()
    return await _run_out(session, principal, run)


# --- файл-источник ------------------------------------------------------------------------


@router.post("/datasets", response_model=DatasetOut, status_code=status.HTTP_201_CREATED)
async def upload_dataset(
    test: VisibleTest,
    file: UploadFile,
    session: DbSession,
    principal: RunAnalysis,
    settings: AppSettings,
) -> DatasetOut:
    """Источник «файл» (S11a): CSV или Parquet, строка на единицу."""
    _require_analysable(test.status)

    async def chunks() -> AsyncIterator[bytes]:
        while chunk := await file.read(CHUNK):
            yield chunk

    dataset = await files.upload(
        session,
        settings=settings,
        company_id=principal.user.company_id,
        test_id=test.id,
        actor_id=principal.user.id,
        filename=file.filename or "",
        chunks=chunks(),
    )
    await session.commit()
    return _dataset_out(dataset)


@router.get("/datasets", response_model=list[DatasetOut])
async def list_datasets(
    test_id: uuid.UUID, session: DbSession, principal: ViewTests
) -> list[DatasetOut]:
    found = await files.list_for_test(
        session, company_id=principal.user.company_id, test_id=test_id
    )
    return [_dataset_out(dataset) for dataset in found]


@router.put("/datasets/{dataset_id}/mapping", response_model=DatasetOut)
async def map_dataset(
    test: VisibleTest,
    dataset_id: uuid.UUID,
    payload: ColumnMapIn,
    session: DbSession,
    principal: RunAnalysis,
) -> DatasetOut:
    """Проверка колонок по плану: какая колонка — единица, вариант, метрики, сегменты."""
    _require_analysable(test.status)
    dataset = await files.get(
        session, company_id=principal.user.company_id, test_id=test.id, dataset_id=dataset_id
    )
    version = await service.plan_in_force(session, test=test)
    await files.set_mapping(
        session,
        dataset=dataset,
        actor_id=principal.user.id,
        column_map=payload.as_map(),
        metrics=list((version.analysis or {}).get("metrics", [])),
        segments=list((version.plan or {}).get("segment_columns") or ()),
    )
    await session.commit()
    return _dataset_out(dataset)


def _require_analysable(current: str) -> None:
    if TestStatus(current) not in service.STARTABLE:
        raise ConflictError("analysis_not_due")


def _dataset_out(dataset: Dataset) -> DatasetOut:
    return DatasetOut(
        id=dataset.id,
        filename=dataset.filename,
        file_format=dataset.file_format,
        size_bytes=dataset.size_bytes,
        rows=dataset.rows,
        columns=dataset.columns,
        column_map=dataset.column_map or {},
        created_at=dataset.created_at,
    )


def _query_out(query_run: QueryRun, *, locale: str) -> AnalysisQueryOut:
    return AnalysisQueryOut(
        id=query_run.id,
        status=QueryStatus(query_run.status),
        sql=query_run.sql_template or query_run.sql,
        estimate_rows=query_run.estimate_rows,
        estimate_bytes=query_run.estimate_bytes,
        estimate_cost=query_run.estimate_cost,
        over_limit=query_run.over_limit,
        error_code=query_run.error_code,
        error_message=error_text(query_run.error_code, locale),
    )


async def _run_out(session: DbSession, principal: Principal, run: AnalysisRun) -> AnalysisRunOut:
    queries = {str(item.id): item for item in await service.query_runs(session, run=run)}
    # Язык вошедшего: прогон показывают только ему, и его язык уже известен.
    locale = principal.user.locale
    test = await tests.get_test(session, company_id=run.company_id, test_id=run.test_id)
    signer = can(principal.user.role, Permission.CONFIRM_DEVIATIONS) and (
        principal.user.id in await review.plan_signers(session, test=test)
    )
    return AnalysisRunOut(
        id=run.id,
        status=AnalysisStatus(run.status),
        source=run.source,
        dataset_id=run.dataset_id,
        plan_version_id=run.plan_version_id,
        metrics=[
            AnalysisMetricOut(
                metric_id=item["metric_id"],
                role=item["role"],
                metric_type=item["metric_type"],
                metric_version_id=item.get("metric_version_id"),
                skipped=item.get("skipped"),
                sql_edited=bool(item.get("sql_edited")),
                query=(
                    _query_out(queries[item["query_run_id"]], locale=locale)
                    if item.get("query_run_id") in queries
                    else None
                ),
            )
            for item in run.queries
        ],
        deviations=run.deviations,
        confirmed_by=run.confirmed_by,
        confirmed_at=run.confirmed_at,
        steps=run.steps,
        questions=run.questions,
        # Результат открывается только готовым: пока ждут ответа на вопрос о
        # данных, числа не должны подталкивать к ответу.
        results=run.results if run.status == AnalysisStatus.DONE else {},
        error_code=run.error_code,
        error_message=error_text(run.error_code, locale),
        created_by=run.created_by,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        can_confirm=run.status == AnalysisStatus.AWAITING_CONFIRMATION and signer,
    )
