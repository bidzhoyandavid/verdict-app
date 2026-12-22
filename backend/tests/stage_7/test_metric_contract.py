"""Договор SQL метрики: строка на единицу, агрегаты — обёрткой в хранилище (этап 7, шаг 2).

Контрольный набор: SQL без `unit_id` и значения отклоняется при сохранении;
обёртка считает в хранилище то же, что код посчитал бы по строкам, — в
PostgreSQL и в ClickHouse; разброс отношения — по дельта-методу; в журнал идёт
написанный человеком SQL, а выполняется обёртка.
"""

from __future__ import annotations

import math
import statistics

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeCompany, csrf
from tests.stage_2.test_adapters import ch, pg
from tests.stage_3.conftest import API, Fixture, sign_in
from tests.stage_3.test_catalog_api import create_metric
from tests.stage_3.test_catalog_check import metric_with_sql
from verdict.config import Settings
from verdict.core.errors import ConflictError
from verdict.modules.catalog import check, contract
from verdict.modules.catalog.models import MetricType
from verdict.modules.warehouse import runner
from verdict.modules.warehouse.adapters import Limits, QueryResult
from verdict.modules.warehouse.models import Driver, QueryStatus

pytestmark = pytest.mark.stage_7

PG_MEAN = "SELECT id AS unit_id, amount AS value FROM shop.orders"
PG_RATIO = (
    "SELECT user_id AS unit_id, count(*) AS numerator, sum(amount) AS denominator "
    "FROM shop.orders GROUP BY user_id"
)
# Строки сверки читает только тест: в продукте их никто не получает.
ROWS = Limits(timeout_seconds=10, max_result_rows=100_000)
CH_MEAN = "SELECT event_id AS unit_id, toFloat64(revenue) AS value FROM shop.events"


@pytest.mark.parametrize(
    ("metric_type", "sql", "missing"),
    [
        (MetricType.PROPORTION, "SELECT count(*) AS units FROM shop.orders", "unit_id, value"),
        (MetricType.MEAN, "SELECT id AS unit_id, amount FROM shop.orders", "value"),
        (MetricType.RATIO, "SELECT id AS unit_id, amount AS value FROM shop.orders", "numerator"),
    ],
)
def test_sql_without_the_contract_columns_is_refused(
    metric_type: MetricType, sql: str, missing: str
) -> None:
    with pytest.raises(ConflictError) as failure:
        contract.require_columns(sql, metric_type=metric_type, driver=Driver.POSTGRES)
    assert failure.value.code == "metric_sql_contract"
    assert failure.value.details["missing"].startswith(missing)


def test_star_is_left_to_the_warehouse() -> None:
    """`*` разбор не раскроет: колонки проверит выполнение обёртки, а не отказ."""
    contract.require_columns(
        "SELECT * FROM shop.orders", metric_type=MetricType.MEAN, driver=Driver.POSTGRES
    )


def test_template_params_do_not_break_the_check() -> None:
    contract.require_columns(
        "SELECT user_id AS unit_id, 1 AS value FROM {exposure} "
        "WHERE assigned_at >= {start} AND experiment = {experiment}",
        metric_type=MetricType.PROPORTION,
        driver=Driver.POSTGRES,
    )


async def test_save_refuses_sql_outside_the_contract(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.analyst)
    metric = await create_metric(api)

    response = await api.post(
        f"{API}/catalog/metrics/{metric['id']}/versions",
        json={
            "sql": "SELECT count(*) AS units FROM shop.orders",
            "connection_id": str(people.connection.id),
        },
        headers=csrf(api),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "metric_sql_contract"


async def _rows(driver: Driver, sql: str) -> QueryResult:
    adapter = pg() if driver is Driver.POSTGRES else ch()
    return await adapter.execute(sql, ROWS)


@pytest.mark.parametrize(
    ("driver", "sql"), [(Driver.POSTGRES, PG_MEAN), (Driver.CLICKHOUSE, CH_MEAN)]
)
async def test_wrapper_matches_the_numbers_of_the_rows(driver: Driver, sql: str) -> None:
    """Агрегаты в хранилище — те же, что код посчитал бы по строкам."""
    wrapped = await _rows(driver, contract.wrap(sql, metric_type=MetricType.MEAN, driver=driver))
    found = check.aggregates(None, wrapped)

    values = [
        float(row[0])
        for row in (await _rows(driver, f"SELECT value FROM ({sql}) AS t")).rows  # noqa: S608 — SQL теста, не ввод
    ]
    assert found["units"] == len(values)
    assert found["null_share"] == 0.0
    assert found["value"] == pytest.approx(statistics.fmean(values))
    assert found["std"] == pytest.approx(statistics.stdev(values))


async def test_ratio_spread_matches_the_linearization_of_the_rows() -> None:
    class _Metric:
        metric_type = MetricType.RATIO

    wrapped = await _rows(
        Driver.POSTGRES,
        contract.wrap(PG_RATIO, metric_type=MetricType.RATIO, driver=Driver.POSTGRES),
    )
    found = check.aggregates(_Metric(), wrapped)  # type: ignore[arg-type]

    rows = (
        await _rows(Driver.POSTGRES, f"SELECT numerator, denominator FROM ({PG_RATIO}) AS t")  # noqa: S608 — SQL теста, не ввод
    ).rows
    numerators = [float(row[0]) for row in rows]
    denominators = [float(row[1]) for row in rows]
    ratio = sum(numerators) / sum(denominators)
    linear = [n - ratio * d for n, d in zip(numerators, denominators, strict=True)]
    expected = statistics.stdev(linear) / statistics.fmean(denominators)

    assert found["units"] == len(rows)
    assert found["value"] == pytest.approx(ratio, rel=1e-5)
    assert found["std"] == pytest.approx(expected, rel=1e-4)
    assert math.isfinite(found["std"])


async def test_journal_keeps_the_human_sql_and_runs_the_wrapper(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    version = await metric_with_sql(
        db, settings, created, sql=PG_RATIO, metric_type=MetricType.RATIO
    )

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()
    assert await check.finish_check(db, run_id=verdict.run.id, settings=settings) == (
        QueryStatus.DONE
    )
    await db.commit()

    run = await runner.get_run(db, company_id=created.company.id, run_id=verdict.run.id)
    assert run.sql_template == PG_RATIO
    assert f") AS {contract.ALIAS}" in run.sql
    assert run.result_aggregates["units"] == 2000
    assert run.result_aggregates["std"] > 0
    assert run.result_aggregates["metric_type"] == MetricType.RATIO
