"""Запрос базовых значений на проверке дизайна (R4, S9 «Изменить SQL»).

Порядок тот же, что у любого запроса к хранилищу клиента (правило 15.1):
разбор и оценка сразу, выполнение — в воркере, дороже лимита — после решения
человека. Отсюда добавляется только то, что знает тест: кто вправе править SQL,
за какой период берутся базовые значения и как ответ попадает в план.

Выполненный запрос сам план не меняет. Аналитик видит числа и применяет их
отдельным действием — новой версией плана со ссылкой на этот запрос.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verdict.config import Settings
from verdict.core.errors import ConflictError, NotFoundError, register_messages
from verdict.modules.catalog import check as catalog_check
from verdict.modules.catalog import contract
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import Metric, QueryExample
from verdict.modules.tests import plan_diff, repo, review, service
from verdict.modules.tests.models import Test, TestPlanVersion
from verdict.modules.warehouse import runner, template
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.models import QueryRun, QuerySource, QueryStatus

register_messages(
    {
        "baseline_not_ready": {
            "ru": "Запрос базовых значений ещё не выполнен или завершился ошибкой.",
            "en": "The baseline query has not finished, or it failed.",
        },
        "baseline_no_value": {
            "ru": "Запрос не дал значения метрики: проверьте, что он возвращает строку "
            "на единицу с колонками unit_id и value (для отношения — numerator и denominator).",
            "en": "The query gave no metric value: check that it returns one row per unit "
            "with unit_id and value (numerator and denominator for a ratio).",
        },
        "baseline_no_metric": {
            "ru": "У теста нет главной метрики: базовое значение считать не для чего.",
            "en": "The test has no primary metric to compute a baseline for.",
        },
        "baseline_bad_period": {
            "ru": "Начало периода должно быть раньше конца.",
            "en": "The period must start before it ends.",
        },
        "baseline_no_connection": {
            "ru": "Нет подключения, на котором можно выполнить запрос.",
            "en": "There is no connection to run the query on.",
        },
    }
)

OBJECT_TYPE = "test"
# Четыре полные недели: дни недели входят поровну, и среднее не зависит от того,
# в какой день аналитик нажал кнопку.
BASELINE_DAYS = 28


async def start(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    sql: str,
    settings: Settings,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    exposure: str = "",
    experiment: str = "",
) -> runner.Verdict:
    """Разобрать и оценить SQL аналитика. Выполняет его воркер (`finish`).

    Строку теста не блокируем: оценка ходит в хранилище клиента, и держать всё
    это время план закрытым незачем — сам запрос ничего в нём не меняет.
    """
    test = await service.get_test(session, company_id=company_id, test_id=test_id)
    await review.require_reviewer(session, test=test, actor_id=actor_id)
    if not sql.strip():
        raise ConflictError("sql_required")

    end = end_at or datetime.now(UTC)
    if start_at is not None and start_at >= end:
        raise ConflictError("baseline_bad_period")
    request = catalog_check.CheckRequest(
        start=start_at or end - timedelta(days=BASELINE_DAYS),
        end=end,
        experiment=experiment,
        exposure=exposure,
    )
    metric = await _primary_metric(session, test=test)
    return await runner.plan(
        session,
        company_id=company_id,
        actor_id=actor_id,
        connection_id=await _connection_id(session, test=test),
        sql=sql,
        source=QuerySource.BASELINE,
        settings=settings,
        values=request.values(template.find_params(sql)),
        object_type=OBJECT_TYPE,
        object_id=test.id,
        # Аналитик правит SQL метрики — строку на единицу; числа плана даёт обёртка.
        wrap=contract.wrapper(metric.metric_type),
    )


async def _primary_metric(session: AsyncSession, *, test: Test) -> Metric:
    if test.primary_metric_id is None:
        raise ConflictError("baseline_no_metric")
    return await catalog.get_metric(
        session, company_id=test.company_id, metric_id=test.primary_metric_id
    )


async def finish(session: AsyncSession, *, run_id: uuid.UUID, settings: Settings) -> QueryStatus:
    """Выполнить запрос в воркере и записать агрегаты: строки наружу не уходят."""
    executed = await runner.execute(session, run_id=run_id, settings=settings)
    run = executed.run
    if executed.result is None or run.object_id is None:
        return QueryStatus(run.status)
    test = await service.get_test(session, company_id=run.company_id, test_id=run.object_id)
    metric = (
        await catalog.get_metric(
            session, company_id=run.company_id, metric_id=test.primary_metric_id
        )
        if test.primary_metric_id is not None
        else None
    )
    await warehouse.record_aggregates(
        session,
        company_id=run.company_id,
        run_id=run.id,
        aggregates=catalog_check.aggregates(metric, executed.result),
    )
    return QueryStatus(run.status)


async def get_run(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, run_id: uuid.UUID
) -> QueryRun:
    """Запрос этого теста. Чужой — «не найдено», а не «нельзя»."""
    run = await runner.get_run(session, company_id=company_id, run_id=run_id)
    if run.object_type != OBJECT_TYPE or run.object_id != test_id:
        raise NotFoundError()
    return run


async def list_runs(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID
) -> list[QueryRun]:
    return await warehouse.object_runs(
        session,
        company_id=company_id,
        object_type=OBJECT_TYPE,
        object_id=test_id,
        source=QuerySource.BASELINE,
    )


async def confirm(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> QueryRun:
    """Согласие на дорогой запрос. Платит компания: это право роли, а не проверяющего."""
    await _own_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    return await runner.confirm(
        session, company_id=company_id, confirmed_by=actor_id, run_id=run_id
    )


async def refuse(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
) -> QueryRun:
    await _own_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    return await runner.refuse(session, company_id=company_id, actor_id=actor_id, run_id=run_id)


async def _own_run(
    session: AsyncSession, *, company_id: uuid.UUID, test_id: uuid.UUID, run_id: uuid.UUID
) -> None:
    """Запрос ассистента к тому же тесту решают в его чате, не здесь."""
    run = await get_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.source != QuerySource.BASELINE:
        raise NotFoundError()


async def apply(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    version_id: uuid.UUID,
    run_id: uuid.UUID,
) -> tuple[TestPlanVersion, list[plan_diff.Change]]:
    """Перенести числа запроса в план: новая версия, пересчёт, «было — стало»."""
    run = await get_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.status != QueryStatus.DONE:
        raise ConflictError("baseline_not_ready")
    return await review.edit_plan(
        session,
        company_id=company_id,
        actor_id=actor_id,
        test_id=test_id,
        version_id=version_id,
        fields=plan_fields(run),
        baseline_run_id=run.id,
    )


def plan_fields(run: QueryRun) -> dict[str, Any]:
    """Базовые значения из агрегатов запроса.

    Ответ из нескольких строк (например, по дням) не принимается: первая из них
    выдала бы один день за весь период.
    """
    found = run.result_aggregates
    value = found.get("value")
    if value is None or found.get("rows") != 1:
        raise ConflictError("baseline_no_value")
    fields: dict[str, Any] = {"baseline_value": value}
    if found.get("std") is not None:
        fields["baseline_std"] = found["std"]
    days = _period_days(run)
    # Без границ периода в шаблоне неизвестно, за сколько дней собраны единицы:
    # трафик в плане тогда остаётся прежним.
    if days and found.get("units"):
        fields["units_per_day"] = round(found["units"] / days, 2)
    return fields


async def save_example(
    session: AsyncSession,
    *,
    company_id: uuid.UUID,
    actor_id: uuid.UUID,
    test_id: uuid.UUID,
    run_id: uuid.UUID,
    title: str,
    when_to_use: str,
) -> QueryExample:
    """«Сохранить в библиотеку как пример» (S9, M4): удачный запрос — в предложенные."""
    test = await service.get_test(session, company_id=company_id, test_id=test_id)
    await review.require_reviewer(session, test=test, actor_id=actor_id)
    run = await get_run(session, company_id=company_id, test_id=test_id, run_id=run_id)
    if run.status != QueryStatus.DONE:
        raise ConflictError("baseline_not_ready")
    if run.connection_id is None:
        raise ConflictError("baseline_no_connection")
    example, _ = await catalog.propose_example(
        session,
        company_id=company_id,
        actor_id=actor_id,
        title=title,
        connection_id=run.connection_id,
        when_to_use=when_to_use,
        sql=run.sql_template,
        origin={"test_id": str(test_id), "query_run_id": str(run.id)},
    )
    return example


async def _connection_id(session: AsyncSession, *, test: Test) -> uuid.UUID:
    """Где выполнять: там же, где считали раньше, иначе где живёт метрика."""
    active = [
        connection.id
        for connection in await warehouse.list_active_connections(session, test.company_id)
    ]
    wanted: list[uuid.UUID | None] = []
    version = await repo.latest_plan_version(session, company_id=test.company_id, test_id=test.id)
    if version is not None and version.baseline_run_id is not None:
        run = await runner.get_run(
            session, company_id=test.company_id, run_id=version.baseline_run_id
        )
        wanted.append(run.connection_id)
    if test.primary_metric_id is not None:
        metric_version = await catalog.latest_metric_version(
            session, company_id=test.company_id, metric_id=test.primary_metric_id
        )
        wanted.append(metric_version.connection_id if metric_version else None)
    for connection_id in [*wanted, *active]:
        if connection_id is not None and connection_id in active:
            return connection_id
    raise ConflictError("baseline_no_connection")


def _period_days(run: QueryRun) -> float | None:
    params = template.decode(run.params)
    start_at, end_at = params.get("start"), params.get("end")
    if start_at is None or end_at is None:
        return None
    days = float((end_at - start_at).total_seconds()) / 86_400
    return days if days > 0 else None
