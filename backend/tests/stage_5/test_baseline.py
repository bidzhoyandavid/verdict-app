"""SQL базовых значений на проверке (R4): оценка, выполнение, перенос в план, библиотека."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_3.conftest import demo_connection
from tests.stage_5.test_review import Scene, add_sql, approve, build_scene, latest, submit, take
from verdict.config import Settings
from verdict.core.errors import ConflictError, NotFoundError
from verdict.modules.tests import baseline
from verdict.modules.tests import service as tests
from verdict.modules.tests.plan_diff import ChangeGroup
from verdict.modules.warehouse import runner
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.models import QuerySource, QueryStatus

pytestmark = pytest.mark.stage_5

# Доля покупателей с оплаченным заказом: строка на покупателя, как велит договор метрики.
SQL = """
SELECT user_id AS unit_id,
       max(CASE WHEN status = 'paid' THEN 1.0 ELSE 0.0 END) AS value
FROM shop.orders
WHERE created_at >= {start} AND created_at < {end}
GROUP BY user_id
"""


@pytest.fixture
async def scene(db: AsyncSession, settings: Settings) -> Scene:
    """Проверка взята первым аналитиком, витрина подключена."""
    scene = await build_scene(db)
    await demo_connection(db, settings, scene.company_id)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    return scene


async def run_sql(
    db: AsyncSession, scene: Scene, settings: Settings, sql: str = SQL
) -> runner.Verdict:
    verdict = await baseline.start(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        sql=sql,
        settings=settings,
    )
    await db.commit()
    if verdict.may_run and verdict.run.status == QueryStatus.ESTIMATED:
        await baseline.finish(db, run_id=verdict.run.id, settings=settings)
        await db.commit()
    return verdict


async def test_numbers_of_the_query_become_a_plan_version(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    submitted = await latest(db, scene)
    run = (await run_sql(db, scene, settings)).run

    assert (run.status, run.source) == (QueryStatus.DONE, QuerySource.BASELINE)
    assert run.sql_template == SQL.strip()
    # Выполненный запрос плана не трогает: применяет его человек.
    assert (await latest(db, scene)).id == submitted.id

    version, changes = await baseline.apply(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        version_id=submitted.id,
        run_id=run.id,
    )
    await db.commit()

    assert version.number == submitted.number + 1
    assert version.baseline_run_id == run.id
    assert version.plan["baseline_value"] == pytest.approx(run.result_aggregates["value"])
    assert version.plan["units_per_day"] == pytest.approx(
        run.result_aggregates["units"] / baseline.BASELINE_DAYS, abs=0.01
    )
    assert version.estimate["baseline"] == version.plan["baseline_value"]
    assert ChangeGroup.BASELINE_SQL in {change.group for change in changes}


async def test_signed_plan_keeps_the_query_it_was_based_on(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    run = (await run_sql(db, scene, settings)).run
    current = await latest(db, scene)
    await baseline.apply(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        version_id=current.id,
        run_id=run.id,
    )
    approval = await approve(db, scene, scene.first_id)

    with pytest.raises(DBAPIError, match="read-only"):
        await db.execute(
            text("UPDATE test_plan_version SET baseline_run_id = NULL WHERE id = :id"),
            {"id": approval.plan_version_id},
        )


@pytest.mark.parametrize(
    "sql",
    [
        # По дням, а не по единицам: обёртка посчитала бы дни «пользователями».
        "SELECT date_trunc('day', created_at) AS d, 0.5 AS value FROM shop.orders GROUP BY 1",
        "SELECT count(*) AS units FROM shop.orders",
    ],
)
async def test_sql_outside_the_metric_contract_is_refused(
    db: AsyncSession, scene: Scene, settings: Settings, sql: str
) -> None:
    with pytest.raises(ConflictError) as failure:
        await run_sql(db, scene, settings, sql)
    assert failure.value.code == "metric_sql_contract"


async def test_units_without_values_give_no_baseline(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    sql = "SELECT user_id AS unit_id, NULL::float AS value FROM shop.orders GROUP BY user_id"
    run = (await run_sql(db, scene, settings, sql)).run
    assert run.status == QueryStatus.DONE
    assert run.result_aggregates["null_share"] == 1.0
    with pytest.raises(ConflictError) as failure:
        baseline.plan_fields(run)
    assert failure.value.code == "baseline_no_value"


async def test_traffic_is_left_alone_without_a_known_period(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    run = (
        await run_sql(
            db,
            scene,
            settings,
            "SELECT user_id AS unit_id, 0.5 AS value FROM shop.orders GROUP BY user_id",
        )
    ).run
    assert "units_per_day" not in baseline.plan_fields(run)
    assert baseline.plan_fields(run)["baseline_value"] == pytest.approx(0.5)


async def test_spread_of_a_mean_comes_from_the_query(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    run = (
        await run_sql(
            db,
            scene,
            settings,
            "SELECT id AS unit_id, amount AS value FROM shop.orders",
        )
    ).run
    assert baseline.plan_fields(run)["baseline_std"] > 0


async def test_refused_sql_never_reaches_the_plan(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    """Закрытая таблица: отказ разбора виден аналитику, применить нечего."""
    verdict = await run_sql(db, scene, settings, "SELECT id AS unit_id, 1 AS value FROM shop.users")
    assert verdict.run.status == QueryStatus.REFUSED
    with pytest.raises(ConflictError) as failure:
        await baseline.apply(
            db,
            company_id=scene.company_id,
            actor_id=scene.first_id,
            test_id=scene.test_id,
            version_id=(await latest(db, scene)).id,
            run_id=verdict.run.id,
        )
    assert failure.value.code == "baseline_not_ready"


async def test_expensive_query_waits_for_a_person(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    limits = await warehouse.limits(db, scene.company_id)
    limits.max_scanned_rows = 1
    db.add(limits)
    await db.commit()

    verdict = await run_sql(db, scene, settings)

    assert verdict.needs_confirmation
    with pytest.raises(ConflictError) as failure:
        await baseline.finish(db, run_id=verdict.run.id, settings=settings)
    assert failure.value.code == "query_not_confirmed"


async def test_only_the_reviewer_runs_the_query(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    with pytest.raises(ConflictError) as failure:
        await baseline.start(
            db,
            company_id=scene.company_id,
            actor_id=scene.second_id,
            test_id=scene.test_id,
            sql=SQL,
            settings=settings,
        )
    assert failure.value.code == "review_taken"


async def test_query_of_another_test_is_not_found(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    run = (await run_sql(db, scene, settings)).run
    other = await build_scene(db)
    for company_id, test_id in (
        (scene.company_id, uuid.uuid4()),
        (other.company_id, scene.test_id),
    ):
        with pytest.raises(NotFoundError):
            await baseline.get_run(db, company_id=company_id, test_id=test_id, run_id=run.id)


async def test_good_query_goes_to_the_library_as_a_template(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    run = (await run_sql(db, scene, settings)).run
    example = await baseline.save_example(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        run_id=run.id,
        title="Доля оплаченных",
        when_to_use="Базовое значение конверсии",
    )
    await db.commit()

    assert example.status == "proposed"
    assert example.origin == {"test_id": str(scene.test_id), "query_run_id": str(run.id)}
    from verdict.modules.catalog import service as catalog

    version = await catalog.latest_example_version(
        db, company_id=scene.company_id, example_id=example.id
    )
    assert version is not None
    # Шаблон, а не текст с местозаполнителями драйвера.
    assert version.sql == SQL.strip()
    assert version.params == ["start", "end"]


async def test_typed_baseline_drops_the_link_to_the_query(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    run = (await run_sql(db, scene, settings)).run
    version, _ = await baseline.apply(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        version_id=(await latest(db, scene)).id,
        run_id=run.id,
    )
    kept = tests.merge_edit(version, fields={"notes": "ок"})
    typed = tests.merge_edit(version, fields={"baseline_value": 0.42})
    assert (kept.baseline_run_id, typed.baseline_run_id) == (run.id, None)
