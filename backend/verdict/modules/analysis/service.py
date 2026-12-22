"""Прогон анализа: от «Начать анализ» до очереди воркера (этап 7, шаг 4; S11a).

Порядок:

1. **Начать** (`start`): прогон по действующей версии плана, источник — хранилище
   или файл. Тест из «пора анализировать» или «остановлен досрочно» переходит в
   «анализ». Для хранилища сразу собираются запросы по плану и оцениваются:
   S11a показывает их SQL, объём и стоимость до запуска.
2. **Запустить** (`launch`): без отклонений — в очередь сразу, кто бы ни нажал
   (правило 15.5: «строго по плану» может и продакт). С отклонениями — ждёт
   подтверждения проверяющего аналитика (`confirm`).
3. Запрос дороже лимита компании ждёт решения человека с правом (15.1), как и
   любой другой: прогон не уходит в очередь, пока такой запрос не подтверждён.

Права роли проверяет роутер, «проверяющий» — здесь (`review.plan_signers`).
Статус теста меняет только `tests/transitions.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import ConflictError, ForbiddenError, NotFoundError, register_messages
from verdict.modules.analysis import deviations, query
from verdict.modules.analysis.models import (
    ACTIVE,
    AnalysisPurpose,
    AnalysisRun,
    AnalysisSource,
    AnalysisStatus,
)
from verdict.modules.audit import service as audit
from verdict.modules.catalog import contract
from verdict.modules.catalog import service as catalog
from verdict.modules.files import service as files
from verdict.modules.org import service as org
from verdict.modules.tests import assignments, baseline, letters, review, transitions
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import Test, TestPlanVersion, TestStatus
from verdict.modules.warehouse import runner, template
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.models import Driver, QueryRun, QuerySource, QueryStatus

register_messages(
    {
        "analysis_not_waiting": {
            "ru": "Анализ не ждёт ответа.",
            "en": "The analysis is not waiting for an answer.",
        },
        "analysis_answer_invalid": {
            "ru": "Такого вопроса или ответа нет.",
            "en": "There is no such question or answer.",
        },
        "analysis_stopped": {
            "ru": "Анализ остановлен ответом на вопрос.",
            "en": "The analysis was stopped by an answer.",
        },
        "analysis_not_due": {
            "ru": "Анализ начинают, когда тест остановлен или пора анализировать.",
            "en": "The analysis starts once the test is stopped or due.",
        },
        "analysis_in_progress": {
            "ru": "У теста уже есть начатый анализ.",
            "en": "The test already has an analysis in progress.",
        },
        "analysis_needs_assignments": {
            "ru": "В плане не указаны назначения: анализ не знает, кто в какой группе.",
            "en": "The plan has no assignments: the analysis cannot tell the groups.",
        },
        "analysis_needs_dataset": {
            "ru": "Для анализа из файла загрузите файл и сопоставьте колонки.",
            "en": "Upload a file and map its columns to analyse from a file.",
        },
        "analysis_needs_mapping": {
            "ru": "Сопоставьте колонки файла с планом.",
            "en": "Map the file's columns to the plan.",
        },
        "analysis_not_draft": {
            "ru": "Этот анализ уже запущен или закрыт.",
            "en": "This analysis has already started or closed.",
        },
        "analysis_needs_cost_confirmation": {
            "ru": "Запрос анализа дороже лимита компании: нужно решение человека с правом.",
            "en": "An analysis query is above the company limit: a person with the right decides.",
        },
        "analysis_query_refused": {
            "ru": "Запрос анализа отклонён проверкой SQL.",
            "en": "An analysis query was refused by the SQL check.",
        },
        "analysis_not_awaiting": {
            "ru": "Этот анализ не ждёт подтверждения.",
            "en": "This analysis is not waiting for confirmation.",
        },
        "analysis_not_signer": {
            "ru": "Отклонения от плана подтверждает аналитик, одобривший план.",
            "en": "Deviations are confirmed by the analyst who approved the plan.",
        },
    }
)

OBJECT_TYPE = "analysis_run"
# Откуда начинают анализ. «Вывод возвращён» — повторный анализ с учётом вопроса.
STARTABLE = frozenset(
    {
        TestStatus.ANALYSIS_DUE,
        TestStatus.STOPPED_EARLY,
        TestStatus.ANALYSIS,
        TestStatus.CONCLUSION_RETURNED,
    }
)
# Эти статусы теста переходят в «анализ» на старте; остальные уже там или рядом.
_MOVES_TO_ANALYSIS = frozenset({TestStatus.ANALYSIS_DUE, TestStatus.STOPPED_EARLY})


async def get_run(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, run_id: uuid.UUID
) -> AnalysisRun:
    run = await session.scalar(
        select(AnalysisRun).where(
            AnalysisRun.id == run_id,
            AnalysisRun.company_id == company_id,
            AnalysisRun.test_id == test_id,
        )
    )
    if run is None:
        raise NotFoundError()
    return run


async def get_run_any_company(session: AsyncSession, *, run_id: uuid.UUID) -> AnalysisRun:
    """Только воркер: задача несёт id прогона, компанию он узнаёт из строки."""
    run = await session.get(AnalysisRun, run_id)
    if run is None:
        raise NotFoundError()
    return run


async def list_runs(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    purpose: AnalysisPurpose = AnalysisPurpose.ANALYSIS,
) -> list[AnalysisRun]:
    """Прогоны теста, сверху последний. По умолчанию — анализ: проверки из чата
    отчёта вывода не дают и в ходе анализа (S11) не видны."""
    stmt = (
        select(AnalysisRun)
        .where(
            AnalysisRun.company_id == company_id,
            AnalysisRun.test_id == test_id,
            AnalysisRun.purpose == purpose,
        )
        # `now()` — время начала транзакции: два прогона одной транзакции равны по
        # времени, порядок держит id (UUIDv7 растёт со временем).
        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
    )
    return list((await session.scalars(stmt)).all())


async def awaiting_confirmation(
    session: AsyncSession, *, company_id: uuid.UUID, test_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Тесты, чей анализ ждёт подтверждения отклонений (15.5): ход за подписавшим.

    Канбан (S6) спрашивает это для «у кого сейчас»: таблицу прогонов модуль
    тестов сам не читает. Незаконченный прогон у теста один — значит, текущий.
    """
    if not test_ids:
        return set()
    stmt = select(AnalysisRun.test_id).where(
        AnalysisRun.company_id == company_id,
        AnalysisRun.test_id.in_(test_ids),
        AnalysisRun.purpose == AnalysisPurpose.ANALYSIS,
        AnalysisRun.status == AnalysisStatus.AWAITING_CONFIRMATION,
    )
    return set((await session.scalars(stmt)).all())


async def results_of(
    session: AsyncSession, *, company_id: uuid.UUID, run_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Результаты готовых прогонов по id — одним запросом (история тестов, S16-h)."""
    if not run_ids:
        return {}
    stmt = select(AnalysisRun.id, AnalysisRun.results).where(
        AnalysisRun.company_id == company_id,
        AnalysisRun.id.in_(run_ids),
        AnalysisRun.status == AnalysisStatus.DONE,
    )
    return {run_id: dict(results or {}) for run_id, results in (await session.execute(stmt))}


async def plan_in_force(session: AsyncSession, *, test: Test) -> TestPlanVersion:
    """Действующая версия плана: последняя одобренная (15.3)."""
    if test.approved_version_id is None:
        raise ConflictError("analysis_not_due")
    for version in await tests.list_plan_versions(
        session, company_id=test.company_id, test_id=test.id
    ):
        if version.id == test.approved_version_id:
            return version
    raise NotFoundError("test_plan_version")


async def start(
    session: AsyncSession,
    *,
    settings: Settings,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    source: AnalysisSource,
    dataset_id: uuid.UUID | None = None,
) -> AnalysisRun:
    """«Начать анализ» (S11a): прогон в черновике и запросы по плану с оценкой."""
    test = await tests.lock_test(session, company_id=company_id, test_id=test_id)
    if TestStatus(test.status) not in STARTABLE:
        raise ConflictError("analysis_not_due")
    version = await plan_in_force(session, test=test)
    plan = dict(version.plan or {})

    if source is AnalysisSource.FILE:
        if dataset_id is None:
            raise ConflictError("analysis_needs_dataset")
        dataset = await files.get(
            session, company_id=company_id, test_id=test_id, dataset_id=dataset_id
        )
        if not dataset.column_map:
            raise ConflictError("analysis_needs_mapping")
    else:
        dataset_id = None
        missing = assignments.missing(plan)
        if missing:
            raise ConflictError("analysis_needs_assignments", {"fields": missing})

    run = AnalysisRun(
        company_id=company_id,
        test_id=test.id,
        plan_version_id=version.id,
        source=source,
        dataset_id=dataset_id,
        status=AnalysisStatus.DRAFT,
        created_by=actor_id,
    )
    session.add(run)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as error:
        # Живой прогон у теста один — его держит частичный уникальный индекс.
        raise ConflictError("analysis_in_progress") from error

    run.queries = await _metric_queries(
        session, settings=settings, test=test, version=version, run=run
    )
    if TestStatus(test.status) in _MOVES_TO_ANALYSIS:
        await transitions.move(
            session,
            test=test,
            target=TestStatus.ANALYSIS,
            actor_id=actor_id,
            details={"analysis_run_id": str(run.id)},
        )
    await session.flush()
    audit.record(
        session,
        action="analysis.run.created",
        object_type=OBJECT_TYPE,
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"test_id": str(test.id), "source": source.value},
    )
    return run


async def _metric_queries(
    session: AsyncSession,
    *,
    settings: Settings,
    test: Test,
    version: TestPlanVersion,
    run: AnalysisRun,
) -> list[dict[str, Any]]:
    """Метрики плана сравнений и их SQL: главная — закреплённая версия, остальные —
    последняя проверенная. Для хранилища — запрос в журнале с оценкой."""
    found: list[dict[str, Any]] = []
    applied = deviations.stored(run.deviations)
    for metric in (version.analysis or {}).get("metrics", []):
        item: dict[str, Any] = {
            "metric_id": metric["metric_id"],
            "role": metric["role"],
            "metric_type": metric["metric_type"],
        }
        metric_version = await _metric_version(session, test=test, version=version, metric=metric)
        if metric_version is None:
            # Без подписанного SQL метрику не считают: «строго по плану» — только
            # проверенные версии (15.5). Причина видна на S11a и в отчёте.
            found.append({**item, "skipped": "metric_sql_unverified"})
            continue
        item["metric_version_id"] = str(metric_version.id)
        edited = deviations.sql_for(applied, metric["metric_id"])
        if edited is not None:
            item["sql_edited"] = True
        if run.source == AnalysisSource.WAREHOUSE:
            item["query_run_id"] = str(
                await _plan_query(
                    session,
                    settings=settings,
                    test=test,
                    plan=dict(version.plan or {}),
                    run=run,
                    sql=edited if edited is not None else metric_version.sql,
                    metric_type=metric["metric_type"],
                    connection_id=metric_version.connection_id,
                    applied=applied,
                )
            )
        found.append(item)
    return found


async def _metric_version(
    session: AsyncSession, *, test: Test, version: TestPlanVersion, metric: dict[str, Any]
) -> Any:
    if metric["role"] == "primary" and version.metric_version_id is not None:
        return await catalog.get_metric_version(
            session, company_id=test.company_id, version_id=version.metric_version_id
        )
    return await catalog.latest_verified_metric_version(
        session, company_id=test.company_id, metric_id=uuid.UUID(metric["metric_id"])
    )


async def period(session: AsyncSession, *, test: Test) -> tuple[datetime, datetime]:
    """Период теста: с полуночи дня запуска по факт остановки (в поясе компании)."""
    if test.started_on is None or test.stopped_at is None:
        raise ConflictError("analysis_not_due")
    zone = await org.company_zone(session, test.company_id)
    start_at = datetime.combine(test.started_on, time.min, tzinfo=zone).astimezone(UTC)
    return start_at, test.stopped_at


async def _plan_query(
    session: AsyncSession,
    *,
    settings: Settings,
    test: Test,
    plan: dict[str, Any],
    run: AnalysisRun,
    sql: str,
    metric_type: str,
    connection_id: uuid.UUID | None,
    applied: list[deviations.Deviation],
) -> uuid.UUID:
    # Окно отклонения сужает и время назначения, и период метрики: это один период.
    start_at, end_at = deviations.narrowed(await period(session, test=test), applied)
    connection_id = connection_id or await baseline.connection_for(session, test=test)
    connection = await warehouse.get_connection(
        session, company_id=test.company_id, connection_id=connection_id
    )
    text = query.build(
        plan,
        metric_sql=sql,
        metric_type=metric_type,
        extra_segments=deviations.added_segments(applied),
        day=contract.has_day(
            sql,
            driver=Driver(connection.driver),
            default_schema=warehouse.default_schema_of(connection),
        ),
    )
    values: dict[str, Any] = {"start": start_at, "end": end_at}
    if plan.get("experiment_key"):
        values["experiment"] = plan["experiment_key"]
    # `{exposure}` в SQL метрики — таблица назначений этого теста.
    values["exposure"] = plan["assignment_table"]
    used = template.find_params(text)
    verdict = await runner.plan(
        session,
        company_id=test.company_id,
        actor_id=run.created_by,
        connection_id=connection_id,
        sql=text,
        source=QuerySource.ANALYSIS,
        settings=settings,
        values={name: value for name, value in values.items() if name in used},
        object_type=OBJECT_TYPE,
        object_id=run.id,
    )
    return verdict.run.id


async def plan_version(session: AsyncSession, *, run: AnalysisRun) -> TestPlanVersion:
    """Версия плана, по которой начат прогон: она заморожена и не меняется."""
    for version in await tests.list_plan_versions(
        session, company_id=run.company_id, test_id=run.test_id
    ):
        if version.id == run.plan_version_id:
            return version
    raise NotFoundError()


async def answer(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    answers: dict[str, str],
) -> AnalysisRun:
    """Ответы на вопросы конвейера: «продолжить с отметкой» или «остановить».

    Расчёт при «продолжить» уже сделан — ответ открывает результат или
    закрывает прогон. Отклонение данных остаётся в результате при любом ответе:
    его взвешивает проверка вывода.
    """
    run = await _lock_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.status != AnalysisStatus.WAITING_ANSWER:
        raise ConflictError("analysis_not_waiting")
    known = {question["id"]: question for question in run.questions}
    for question_id, value in answers.items():
        question = known.get(question_id)
        if question is None or value not in question["options"]:
            raise ConflictError("analysis_answer_invalid", {"question": question_id})
    now = datetime.now(UTC)
    questions = []
    for question in run.questions:
        if question["id"] in answers:
            question = {
                **question,
                "answer": answers[question["id"]],
                "answered_by": str(actor_id),
                "answered_at": now.isoformat(),
            }
        questions.append(question)
    run.questions = questions
    if all(question["answer"] for question in questions):
        stopped = any(question["answer"] == "stop" for question in questions)
        run.status = AnalysisStatus.CANCELLED if stopped else AnalysisStatus.DONE
        run.error_code = "analysis_stopped" if stopped else ""
        run.finished_at = now
    await session.flush()
    if run.status == AnalysisStatus.DONE:
        await finish(session, run=run, actor_id=actor_id)
    audit.record(
        session,
        action="analysis.run.answered",
        object_type=OBJECT_TYPE,
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"answers": answers, "status": run.status},
    )
    return run


async def set_deviations(
    session: AsyncSession,
    *,
    settings: Settings,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    items: list[dict[str, Any]],
    by_assistant: bool = False,
) -> AnalysisRun:
    """Задать отклонения черновика (S11a): весь список целиком, а не по одному.

    Пишет и экран, и инструмент ассистента — проверка одна, здесь. Отклонения
    над запросом (окно, срез, правка SQL) пересобирают запросы прогона: S11a
    показывает новый SQL и его оценку до запуска. Выполнится прогон только
    после подтверждения подписавшего (`launch` → `confirm`).
    """
    test = await tests.get_test(session, company_id=company_id, test_id=test_id)
    run = await _lock_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.status != AnalysisStatus.DRAFT:
        raise ConflictError("analysis_not_draft")
    version = await plan_version(session, run=run)
    plan = dict(version.plan or {})
    found = deviations.parse(items)
    file_segments: dict[str, str] | None = None
    if run.dataset_id is not None:
        dataset = await files.get(
            session, company_id=company_id, test_id=test_id, dataset_id=run.dataset_id
        )
        file_segments = dict((dataset.column_map or {}).get("segments") or {})
    test_period = await period(session, test=test)
    deviations.check(
        found,
        plan=plan,
        analysis=version.analysis or {},
        from_file=run.source == AnalysisSource.FILE,
        file_segments=file_segments,
        period=test_period,
    )
    metric_types = {
        str(item["metric_id"]): str(item["metric_type"])
        for item in (version.analysis or {}).get("metrics") or ()
    }
    before = {str(item["metric_id"]): item for item in run.queries}
    saved: list[dict[str, Any]] = []
    for item in found:
        entry = item.model_dump(mode="json")
        if isinstance(item, deviations.SqlEdit):
            await _check_edited_sql(
                session, test=test, run=run, version=version, item=item, types=metric_types
            )
            entry["sql_before"] = await _sql_before(
                session, test=test, version=version, query=before.get(str(item.metric_id))
            )
        entry["impact"] = deviations.impact(
            item,
            period=test_period,
            estimate=dict(version.estimate or {}),
            baseline_std=plan.get("baseline_std"),
        )
        saved.append(entry)

    query_level = {item["type"] for item in [*run.deviations, *saved]} & deviations.QUERY_TYPES
    run.deviations = saved
    if query_level and run.source == AnalysisSource.WAREHOUSE:
        run.queries = await _metric_queries(
            session, settings=settings, test=test, version=version, run=run
        )
    await session.flush()
    audit.record(
        session,
        action="analysis.run.deviations",
        object_type=OBJECT_TYPE,
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"types": [item["type"] for item in saved], "by_assistant": by_assistant},
    )
    return run


async def _check_edited_sql(
    session: AsyncSession,
    *,
    test: Test,
    run: AnalysisRun,
    version: TestPlanVersion,
    item: deviations.SqlEdit,
    types: dict[str, str],
) -> None:
    """Правка SQL держит договор метрики: строка на единицу, те же колонки."""
    metric = next(
        (
            m
            for m in (version.analysis or {}).get("metrics") or ()
            if m["metric_id"] == str(item.metric_id)
        ),
        None,
    )
    connection_id = None
    if metric is not None:
        metric_version = await _metric_version(session, test=test, version=version, metric=metric)
        connection_id = metric_version.connection_id if metric_version else None
    connection = await warehouse.get_connection(
        session,
        company_id=test.company_id,
        connection_id=connection_id or await baseline.connection_for(session, test=test),
    )
    catalog.check_metric_sql(
        item.sql, metric_type=types[str(item.metric_id)], driver=Driver(connection.driver)
    )


async def _sql_before(
    session: AsyncSession,
    *,
    test: Test,
    version: TestPlanVersion,
    query: dict[str, Any] | None,
) -> str:
    """SQL метрики по плану — рядом с правкой: S11a подсвечивает разницу."""
    if query is None or not query.get("metric_version_id"):
        return ""
    found = await catalog.get_metric_version(
        session, company_id=test.company_id, version_id=uuid.UUID(query["metric_version_id"])
    )
    return found.sql


async def finish(session: AsyncSession, *, run: AnalysisRun, actor_id: uuid.UUID | None) -> None:
    """Прогон готов: тест — на проверку вывода, подписавшему план — письмо (S11, S15).

    Повторный анализ после возврата вывода идёт из «вывод возвращён» — оттуда
    тот же путь на проверку.
    """
    if run.purpose == AnalysisPurpose.CHECK:
        # Проверка вывода не даёт: тест остаётся там, где был.
        return
    test = await tests.lock_test(session, company_id=run.company_id, test_id=run.test_id)
    if TestStatus(test.status) not in {TestStatus.ANALYSIS, TestStatus.CONCLUSION_RETURNED}:
        return
    await transitions.move(
        session,
        test=test,
        target=TestStatus.CONCLUSION_REVIEW,
        actor_id=actor_id,
        details={"analysis_run_id": str(run.id)},
    )
    # Одобрить вывод может только подписавший план (15.4: «тот же аналитик, если
    # доступен»), и письмо — ему: остальным одобряющим сделать по нему нечего.
    # Ушёл из пула — `plan_signers` отдаёт всех действующих одобряющих.
    await letters.conclusion_review_needed(
        session, test=test, reviewers=await review.plan_signers(session, test=test)
    )


async def query_runs(session: AsyncSession, *, run: AnalysisRun) -> list[QueryRun]:
    found: list[QueryRun] = []
    for item in run.queries:
        if item.get("query_run_id"):
            found.append(
                await runner.get_run(
                    session, company_id=run.company_id, run_id=uuid.UUID(item["query_run_id"])
                )
            )
    return found


async def launch(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> AnalysisRun:
    """«Запустить строго по плану» или «отправить на подтверждение»."""
    run = await _lock_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.status != AnalysisStatus.DRAFT:
        raise ConflictError("analysis_not_draft")
    await _require_queries_ready(session, run=run)
    if run.deviations:
        run.status = AnalysisStatus.AWAITING_CONFIRMATION
        action = "analysis.run.awaiting_confirmation"
        test = await tests.get_test(session, company_id=company_id, test_id=test_id)
        await letters.analysis_confirmation_needed(
            session,
            test=test,
            actor_id=actor_id,
            signers=await review.plan_signers(session, test=test),
            deviations=len(run.deviations),
        )
    else:
        run.status = AnalysisStatus.QUEUED
        action = "analysis.run.queued"
    await session.flush()
    audit.record(
        session,
        action=action,
        object_type=OBJECT_TYPE,
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"deviations": len(run.deviations)},
    )
    return run


async def confirm(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> AnalysisRun:
    """«Подтвердить SQL и запустить» (15.5): только подписавший действующий план."""
    test = await tests.get_test(session, company_id=company_id, test_id=test_id)
    run = await _lock_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.status != AnalysisStatus.AWAITING_CONFIRMATION:
        raise ConflictError("analysis_not_awaiting")
    if actor_id not in await review.plan_signers(session, test=test):
        raise ForbiddenError("analysis_not_signer")
    await _require_queries_ready(session, run=run)
    run.status = AnalysisStatus.QUEUED
    run.confirmed_by = actor_id
    run.confirmed_at = datetime.now(UTC)
    await session.flush()
    audit.record(
        session,
        action="analysis.run.confirmed",
        object_type=OBJECT_TYPE,
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={"deviations": run.deviations},
    )
    return run


async def cancel(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> AnalysisRun:
    """Отменить черновик или ожидание: освобождает тест для нового прогона."""
    run = await _lock_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.status not in {AnalysisStatus.DRAFT, AnalysisStatus.AWAITING_CONFIRMATION}:
        raise ConflictError("analysis_not_draft")
    run.status = AnalysisStatus.CANCELLED
    run.finished_at = datetime.now(UTC)
    await session.flush()
    audit.record(
        session,
        action="analysis.run.cancelled",
        object_type=OBJECT_TYPE,
        object_id=run.id,
        company_id=company_id,
        actor_id=actor_id,
        details={},
    )
    return run


async def _require_queries_ready(session: AsyncSession, *, run: AnalysisRun) -> None:
    for query_run in await query_runs(session, run=run):
        status = QueryStatus(query_run.status)
        if status is QueryStatus.NEEDS_CONFIRMATION:
            raise ConflictError("analysis_needs_cost_confirmation")
        if status not in {QueryStatus.ESTIMATED, QueryStatus.CONFIRMED}:
            raise ConflictError("analysis_query_refused", {"code": query_run.error_code})


async def _lock_run(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, run_id: uuid.UUID
) -> AnalysisRun:
    run = await session.scalar(
        select(AnalysisRun)
        .where(
            AnalysisRun.id == run_id,
            AnalysisRun.company_id == company_id,
            AnalysisRun.test_id == test_id,
        )
        .with_for_update()
    )
    if run is None:
        raise NotFoundError()
    return run


def is_active(run: AnalysisRun) -> bool:
    return AnalysisStatus(run.status) in ACTIVE
