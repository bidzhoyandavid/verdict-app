"""Сборка отчёта по готовому прогону анализа (S12, S12b; этап 8, шаг 2).

Отчёт ничего не пересчитывает: числа — из результата прогона, журнал — из
запросов анализа, люди — из участников компании. Поэтому числа отчёта всегда
совпадают с AnalysisRun (контрольный набор ТЗ 17.10). Чужие таблицы читаются
только через сервисы их модулей.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.core.errors import ConflictError, NotFoundError, register_messages
from verdict.modules.analysis import conclusion, extra
from verdict.modules.analysis import service as analysis
from verdict.modules.analysis.models import (
    AnalysisPurpose,
    AnalysisRun,
    AnalysisSource,
    AnalysisStatus,
)
from verdict.modules.catalog import service as catalog
from verdict.modules.files import service as files
from verdict.modules.org import service as org
from verdict.modules.reports import charts, explain
from verdict.modules.reports.schemas import (
    ConclusionDecisionOut,
    ConclusionReviewOut,
    DataDeviationOut,
    ExtraCheckOut,
    PersonOut,
    ReportMetricOut,
    ReportOut,
    ReportQueryOut,
)
from verdict.modules.tests import service as tests

register_messages(
    {
        "report_not_ready": {
            "ru": "Отчёт появится, когда анализ будет готов.",
            "en": "The report appears once the analysis is done.",
        },
    }
)


async def find_run(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
) -> AnalysisRun:
    """Прогон отчёта: названный или последний готовый.

    Прежние прогоны остаются: по ним одобряли или возвращали вывод, и
    карточка теста (S17) показывает и их.
    """
    if run_id is not None:
        run = await analysis.get_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
        if run.purpose != AnalysisPurpose.ANALYSIS:
            # Проверка — часть отчёта своего анализа, а не отчёт.
            raise NotFoundError()
        if run.status != AnalysisStatus.DONE:
            raise ConflictError("report_not_ready")
        return run
    for run in await analysis.list_runs(session, company_id=company_id, test_id=test_id):
        if run.status == AnalysisStatus.DONE:
            return run
    raise NotFoundError()


async def build(
    session: AsyncSession, *, run: AnalysisRun, locale: str, actor_id: uuid.UUID
) -> ReportOut:
    results = run.results or {}
    people = {
        member.user.id: member.user.name
        for member in await org.list_members(session, run.company_id)
    }

    def person(raw: Any) -> PersonOut | None:
        if not raw:
            return None
        user_id = raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))
        return PersonOut(id=user_id, name=people.get(user_id, ""))

    names = await _metric_names(session, run, results)
    metrics = [_metric(item, names) for item in results.get("metrics") or ()]

    return ReportOut(
        run_id=run.id,
        test_id=run.test_id,
        plan_version_id=run.plan_version_id,
        source=run.source,
        dataset=await _dataset(session, run),
        finished_at=run.finished_at,
        alpha=float(results.get("alpha") or 0.05),
        control=str(results.get("control") or ""),
        variants=list(results.get("variants") or ()),
        groups=dict(results.get("groups") or {}),
        verdict=dict(results.get("verdict") or {}),
        metrics=metrics,
        checks=explain.checks(results),
        segments=list(results.get("segments") or ()),
        instructions=list(run.deviations or ()),
        instructions_confirmed_by=person(run.confirmed_by),
        instructions_confirmed_at=run.confirmed_at,
        data_deviations=_data_deviations(results, run.questions or [], person),
        queries=await _queries(session, run, names, person),
        extra_checks=[
            _extra(check, names, person)
            for check in await extra.list_checks(
                session, company_id=run.company_id, test_id=run.test_id, parent_run_id=run.id
            )
        ],
        charts=_charts(results, names, locale),
        review=await _review(session, run=run, actor_id=actor_id, person=person),
    )


async def _review(
    session: AsyncSession, *, run: AnalysisRun, actor_id: uuid.UUID, person: Any
) -> ConclusionReviewOut:
    test = await tests.get_test(session, company_id=run.company_id, test_id=run.test_id)
    found = await conclusion.standing(session, test=test, run=run, actor_id=actor_id)
    latest = await extra.latest_analysis(session, company_id=run.company_id, test_id=run.test_id)
    return ConclusionReviewOut(
        reviewers=[person(user_id) for user_id in found.reviewer_ids],
        # Решают по последнему анализу: старый отчёт — только для чтения.
        can_decide=found.can_decide and latest is not None and latest.id == run.id,
        needs_early_confirmation=found.needs_early_confirmation,
        history=[
            ConclusionDecisionOut(
                decision=item.decision,
                comment=item.comment,
                reviewer=person(item.reviewer_id),
                run_id=item.analysis_run_id,
                created_at=item.created_at,
            )
            for item in await conclusion.history(session, test=test)
        ],
    )


async def _metric_names(
    session: AsyncSession, run: AnalysisRun, results: dict[str, Any]
) -> dict[str, str | None]:
    ids = {item["metric_id"] for item in results.get("metrics") or ()}
    ids |= {item["metric_id"] for item in run.queries or ()}
    names: dict[str, str | None] = {}
    for metric_id in ids:
        try:
            found = await catalog.get_metric(
                session, company_id=run.company_id, metric_id=uuid.UUID(metric_id)
            )
        except NotFoundError:
            names[metric_id] = None
            continue
        names[metric_id] = found.name
    return names


def _metric(item: dict[str, Any], names: dict[str, str | None]) -> ReportMetricOut:
    return ReportMetricOut(
        metric_id=item["metric_id"],
        name=names.get(item["metric_id"]),
        role=item["role"],
        metric_type=item["metric_type"],
        direction=item.get("direction") or "up",
        method=explain.method(item),
        comparisons=item.get("comparisons") or [],
        outliers=item.get("outliers"),
        dynamics=item.get("dynamics") or {"skipped": "no_day"},
    )


async def _dataset(session: AsyncSession, run: AnalysisRun) -> dict[str, Any] | None:
    if run.source != AnalysisSource.FILE or run.dataset_id is None:
        return None
    dataset = await files.get(
        session, company_id=run.company_id, test_id=run.test_id, dataset_id=run.dataset_id
    )
    return {
        "id": str(dataset.id),
        "filename": dataset.filename,
        "rows": dataset.rows,
        "columns": dataset.columns,
        "column_map": dataset.column_map,
    }


def _data_deviations(
    results: dict[str, Any], questions: list[dict[str, Any]], person: Any
) -> list[DataDeviationOut]:
    """Расхождение и ответ на вопрос о нём: ответ при SRM видит аналитик (S11)."""
    found: list[DataDeviationOut] = []
    for item in results.get("deviations") or ():
        facts = {key: value for key, value in item.items() if key != "code"}
        question = next(
            (
                q
                for q in questions
                if q["code"] == item["code"]
                and (q.get("facts") or {}).get("metric_id") == facts.get("metric_id")
            ),
            None,
        )
        answered_at = (question or {}).get("answered_at")
        found.append(
            DataDeviationOut(
                code=item["code"],
                facts=facts,
                answer=(question or {}).get("answer"),
                answered_by=person((question or {}).get("answered_by")),
                answered_at=datetime.fromisoformat(answered_at) if answered_at else None,
            )
        )
    return found


async def _queries(
    session: AsyncSession, run: AnalysisRun, names: dict[str, str | None], person: Any
) -> list[ReportQueryOut]:
    journal = {str(item.id): item for item in await analysis.query_runs(session, run=run)}
    data_step = next((step for step in run.steps or () if step.get("name") == "data"), {})
    facts = data_step.get("details") or {}
    found: list[ReportQueryOut] = []
    for item in run.queries or ():
        query_run = journal.get(str(item.get("query_run_id")))
        if query_run is None:
            continue
        found.append(
            ReportQueryOut(
                metric_id=item["metric_id"],
                metric_name=names.get(item["metric_id"]),
                status=query_run.status,
                sql=query_run.sql_template or query_run.sql,
                params=query_run.params or {},
                elapsed_ms=query_run.elapsed_ms,
                result_rows=query_run.result_rows,
                estimate_bytes=query_run.estimate_bytes,
                estimate_cost=query_run.estimate_cost,
                run_by=person(query_run.actor_id),
                cost_confirmed_by=person(query_run.confirmed_by),
                cost_confirmed_at=query_run.confirmed_at,
                columns=list((query_run.result_shape or {}).get("columns") or ()),
                facts=facts.get(item["metric_id"]) or {},
                finished_at=query_run.finished_at,
            )
        )
    return found


def _extra(check: AnalysisRun, names: dict[str, str | None], person: Any) -> ExtraCheckOut:
    """Проверка в отчёте: только числа сравнений — графики у неё не рисуются."""
    results = check.results if check.status == AnalysisStatus.DONE else {}
    return ExtraCheckOut(
        run_id=check.id,
        status=check.status,
        request=check.request,
        requested_by=person(check.created_by),
        created_at=check.created_at,
        finished_at=check.finished_at,
        variations=extra.variations(check),
        questions=[question["code"] for question in check.questions],
        verdict=dict(results.get("verdict") or {}),
        groups=dict(results.get("groups") or {}),
        metrics=[
            {
                "metric_id": metric["metric_id"],
                "name": names.get(metric["metric_id"]),
                "role": metric["role"],
                "metric_type": metric["metric_type"],
                "comparisons": metric.get("comparisons") or [],
            }
            for metric in results.get("metrics") or ()
        ],
        error_code=check.error_code,
    )


def _charts(
    results: dict[str, Any], names: dict[str, str | None], locale: str
) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any] | None] = {}
    for metric in results.get("metrics") or ():
        metric_id = metric["metric_id"]
        name = names.get(metric_id) or metric_id
        found[f"effect:{metric_id}"] = charts.effect(metric, name=name, locale=locale)
        found[f"cumulative:{metric_id}"] = charts.cumulative(metric, name=name, locale=locale)
        found[f"daily:{metric_id}"] = charts.daily(metric, name=name, locale=locale)
        found[f"distribution:{metric_id}"] = charts.distribution(metric, name=name, locale=locale)
    for index, report in enumerate(results.get("segments") or ()):
        found[f"segments:{index}"] = charts.segments(report, locale=locale)
    return {key: value for key, value in found.items() if value is not None}
