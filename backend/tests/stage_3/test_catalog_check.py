"""Проверка SQL каталога на данных и отметка «проверено» (этап 3, шаг 3).

Контрольный набор этапа 3: проверка идёт через исполнитель этапа 2 и пишется
в `QueryRun` со ссылкой на версию; наружу уходят только агрегаты; продакт не
может отметить «проверено»; версию без удачной проверки подписать нельзя.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import (
    WAREHOUSE_DATABASE,
    WAREHOUSE_PASSWORD,
    WAREHOUSE_PG_HOST,
    WAREHOUSE_PG_PORT,
    MakeCompany,
    MakeUser,
)
from verdict.config import Settings
from verdict.core.errors import ConflictError, NotFoundError
from verdict.modules.audit.models import AuditLog
from verdict.modules.catalog import check
from verdict.modules.catalog import repo as catalog_repo
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricType, MetricVersion, SqlStatus
from verdict.modules.catalog.service import MetricDraft, SqlDraft
from verdict.modules.catalog.tasks import run_check
from verdict.modules.org.models import Role, User
from verdict.modules.org.permissions import MATRIX, Permission
from verdict.modules.org.service import NewCompany
from verdict.modules.warehouse import runner
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.adapters import QueryResult
from verdict.modules.warehouse.models import Connection, Driver, QueryRun, QueryStatus
from verdict.modules.warehouse.service import ConnectionCheck, ConnectionDraft, TableChoice
from verdict.worker import use_sessions

from .test_catalog_model import metric_draft

pytestmark = pytest.mark.stage_3

PASSED = ConnectionCheck(ok=True, read_only=True, server_version="16", schemas=1, tables=3)

UNITS_SQL = (
    "SELECT id AS unit_id, 1 AS value FROM shop.orders "
    "WHERE created_at >= {start} AND created_at < {end}"
)
VALUE_SQL = "SELECT id AS unit_id, amount AS value FROM shop.orders"


async def demo_connection(
    db: AsyncSession, settings: Settings, company_id: uuid.UUID
) -> Connection:
    connection = await warehouse.create_connection(
        db,
        company_id=company_id,
        actor_id=None,
        draft=ConnectionDraft(
            name="Витрина",
            driver=Driver.POSTGRES,
            host=WAREHOUSE_PG_HOST,
            port=WAREHOUSE_PG_PORT,
            database=WAREHOUSE_DATABASE,
            username="verdict_ro",
        ),
        secret=WAREHOUSE_PASSWORD,
        check=PASSED,
        settings=settings,
    )
    await warehouse.set_visible_tables(
        db,
        company_id=company_id,
        actor_id=None,
        connection_id=connection.id,
        tables=[TableChoice("shop", "orders"), TableChoice("shop", "experiment_assignment")],
    )
    await db.commit()
    return connection


async def metric_with_sql(
    db: AsyncSession,
    settings: Settings,
    created: NewCompany,
    *,
    sql: str = UNITS_SQL,
    name: str = "Конверсия в заказ",
    metric_type: MetricType = MetricType.PROPORTION,
) -> MetricVersion:
    connection = await demo_connection(db, settings, created.company.id)
    draft = metric_draft(name)
    metric = await catalog.create_metric(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=MetricDraft(
            name=draft.name,
            unit=draft.unit,
            metric_type=metric_type,
            direction=draft.direction,
            definition=draft.definition,
            aliases=draft.aliases,
        ),
    )
    version = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        metric_id=metric.id,
        draft=SqlDraft(sql=sql, connection_id=connection.id),
    )
    await db.commit()
    return version


async def analyst_of(make_user: MakeUser, created: NewCompany) -> User:
    """Аналитик компании: подпись «проверено» ставит только он (раздел 16)."""
    user: User = await make_user(company_id=created.company.id, role=Role.ANALYST)
    return user


async def test_check_plans_the_query_with_a_link_to_the_version(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    version = await metric_with_sql(db, settings, created)

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()

    assert verdict.may_run
    assert verdict.run.status == QueryStatus.ESTIMATED
    assert verdict.run.object_type == check.METRIC_VERSION
    assert verdict.run.object_id == version.id
    # Период по умолчанию — семь дней: проверяем SQL, а не считаем метрику.
    start = datetime.fromisoformat(verdict.run.params["start"])
    end = datetime.fromisoformat(verdict.run.params["end"])
    assert end - start == timedelta(days=check.DEFAULT_PERIOD_DAYS)


async def test_check_writes_aggregates_and_shape_but_no_rows(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    version = await metric_with_sql(db, settings, created, sql=VALUE_SQL)

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()
    status = await check.finish_check(db, run_id=verdict.run.id, settings=settings)
    await db.commit()

    assert status == QueryStatus.DONE
    run = await runner.get_run(db, company_id=created.company.id, run_id=verdict.run.id)
    assert run.result_aggregates["units"] == 5000
    assert run.result_aggregates["value"] > 0
    assert run.result_aggregates["null_share"] == 0.0
    assert [column["name"] for column in run.result_shape["columns"]] == [
        "units",
        "filled",
        "value",
        "std",
    ]
    assert run.result_aggregates["std"] > 0
    # В журнале — написанный человеком SQL, выполнялась обёртка вокруг него.
    assert run.sql_template == VALUE_SQL
    assert "verdict_metric" in run.sql
    # Строк данных в журнале нет — только их число (ТЗ 9).
    assert run.result_rows == 1
    assert "rows" not in run.result_shape or run.result_shape["rows"] == 1


async def test_metric_without_connection_cannot_be_checked(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Особое состояние S4: SQL написать можно и без подключения, проверить — нет."""
    created = await make_company()
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    version = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=None,
        metric_id=metric.id,
        draft=SqlDraft(sql="SELECT id AS unit_id, 1 AS value FROM shop.orders", dialect="postgres"),
    )
    await db.commit()

    with pytest.raises(ConflictError) as error:
        await check.check_metric_version(
            db,
            company_id=created.company.id,
            actor_id=None,
            version_id=version.id,
            request=check.CheckRequest(),
            settings=settings,
        )
    assert error.value.code == "check_needs_connection"


async def test_check_asks_for_the_experiment_id_when_the_sql_expects_it(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    version = await metric_with_sql(
        db,
        settings,
        created,
        sql="SELECT user_id AS unit_id, 1 AS value FROM shop.experiment_assignment "
        "WHERE experiment = {experiment}",
    )

    with pytest.raises(ConflictError) as error:
        await check.check_metric_version(
            db,
            company_id=created.company.id,
            actor_id=created.owner.id,
            version_id=version.id,
            request=check.CheckRequest(),
            settings=settings,
        )
    assert error.value.code == "check_needs_experiment"


async def test_version_of_another_company_is_not_found(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    first = await make_company()
    second = await make_company()
    version = await metric_with_sql(db, settings, first)

    with pytest.raises(NotFoundError):
        await check.check_metric_version(
            db,
            company_id=second.company.id,
            actor_id=second.owner.id,
            version_id=version.id,
            request=check.CheckRequest(),
            settings=settings,
        )


async def test_version_cannot_be_verified_without_a_successful_check(
    db: AsyncSession,
    settings: Settings,
    make_company: MakeCompany,
    make_user: MakeUser,
) -> None:
    """Иначе «проверено» — кнопка доверия к себе, а не к данным."""
    created = await make_company()
    analyst = await analyst_of(make_user, created)
    version = await metric_with_sql(db, settings, created)

    with pytest.raises(ConflictError) as error:
        await check.verify_metric_version(
            db,
            company_id=created.company.id,
            actor_id=analyst.id,
            version_id=version.id,
        )
    assert error.value.code == "version_not_checked"
    assert version.verified_at is None


async def test_verified_version_changes_the_sql_status(
    db: AsyncSession,
    settings: Settings,
    make_company: MakeCompany,
    make_user: MakeUser,
) -> None:
    created = await make_company()
    analyst = await analyst_of(make_user, created)
    version = await metric_with_sql(db, settings, created)

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=analyst.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()
    await check.finish_check(db, run_id=verdict.run.id, settings=settings)
    await db.commit()

    signed = await check.verify_metric_version(
        db,
        company_id=created.company.id,
        actor_id=analyst.id,
        version_id=version.id,
    )
    await db.commit()

    assert signed.verified_by == analyst.id
    assert signed.verified_at is not None
    versions = await catalog_repo.list_metric_versions(
        db, company_id=created.company.id, metric_id=version.metric_id
    )
    assert catalog.sql_status(versions) == SqlStatus.VERIFIED

    actions = (
        await db.scalars(select(AuditLog.action).where(AuditLog.company_id == created.company.id))
    ).all()
    assert "catalog.metric_version.verified" in actions


async def test_version_is_not_verified_twice(
    db: AsyncSession,
    settings: Settings,
    make_company: MakeCompany,
    make_user: MakeUser,
) -> None:
    created = await make_company()
    analyst = await analyst_of(make_user, created)
    version = await metric_with_sql(db, settings, created)

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=analyst.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()
    await check.finish_check(db, run_id=verdict.run.id, settings=settings)
    await db.commit()
    await check.verify_metric_version(
        db, company_id=created.company.id, actor_id=analyst.id, version_id=version.id
    )
    await db.commit()

    with pytest.raises(ConflictError) as error:
        await check.verify_metric_version(
            db, company_id=created.company.id, actor_id=analyst.id, version_id=version.id
        )
    assert error.value.code == "version_already_verified"


async def test_new_version_is_unverified_again(
    db: AsyncSession,
    settings: Settings,
    make_company: MakeCompany,
    make_user: MakeUser,
) -> None:
    """Правило 15.2: правка проверенного SQL возвращает «нужна проверка»."""
    created = await make_company()
    analyst = await analyst_of(make_user, created)
    version = await metric_with_sql(db, settings, created)

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=analyst.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()
    await check.finish_check(db, run_id=verdict.run.id, settings=settings)
    await db.commit()
    await check.verify_metric_version(
        db, company_id=created.company.id, actor_id=analyst.id, version_id=version.id
    )
    await db.commit()

    second = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=analyst.id,
        metric_id=version.metric_id,
        draft=SqlDraft(sql=VALUE_SQL, connection_id=version.connection_id),
    )
    await db.commit()

    versions = await catalog_repo.list_metric_versions(
        db, company_id=created.company.id, metric_id=version.metric_id
    )
    assert catalog.sql_status(versions) == SqlStatus.NEEDS_CHECK
    assert second.verified_at is None
    # Прежняя подпись цела: на неё ссылаются одобренные планы тестов.
    assert versions[-1].verified_at is not None

    with pytest.raises(ConflictError) as error:
        await check.verify_metric_version(
            db, company_id=created.company.id, actor_id=analyst.id, version_id=second.id
        )
    assert error.value.code == "version_not_checked"


async def test_check_of_another_company_does_not_count(
    db: AsyncSession,
    settings: Settings,
    make_company: MakeCompany,
    make_user: MakeUser,
) -> None:
    """Удачная проверка ищется внутри компании: чужой запуск не подписывает."""
    created = await make_company()
    analyst = await analyst_of(make_user, created)
    version = await metric_with_sql(db, settings, created)
    other = await make_company()

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=analyst.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()
    await check.finish_check(db, run_id=verdict.run.id, settings=settings)
    await db.commit()

    run = await db.scalar(select(QueryRun).where(QueryRun.id == verdict.run.id))
    assert run is not None
    assert run.company_id == created.company.id
    found = await warehouse.successful_check(
        db,
        company_id=other.company.id,
        object_type=check.METRIC_VERSION,
        object_id=version.id,
    )
    assert found is None


def test_only_analyst_signs_the_sql() -> None:
    """Раздел 16: у владельца в строке «отметить проверенным» прочерк."""
    assert MATRIX[Permission.VERIFY_CATALOG_SQL] == frozenset({Role.ANALYST})


def test_aggregates_are_taken_from_named_columns() -> None:
    result = QueryResult(columns=("units", "value"), rows=((100, 0.25),))

    found = check.aggregates(None, result)

    assert found["units"] == 100
    assert found["value"] == 0.25
    assert found["null_share"] == 0.0


def test_ratio_metric_gets_its_value_and_spread_from_the_wrapper() -> None:
    """Значение отношения и его разброс считает код, а не модель и не глазомер."""

    class _Metric:
        metric_type = MetricType.RATIO

    # 4 единицы: числитель 1, 2, 3, 4 и знаменатель 2, 2, 4, 4 — суммы 10 и 12.
    columns = (
        "units",
        "filled",
        "numerator",
        "denominator",
        "numerator_var",
        "denominator_var",
        "covariance",
    )
    result = QueryResult(columns=columns, rows=((4, 4, 10, 12, 5 / 3, 4 / 3, 4 / 3),))

    found = check.aggregates(_Metric(), result)  # type: ignore[arg-type]

    ratio = 10 / 12
    linear = [n - ratio * d for n, d in ((1, 2), (2, 2), (3, 4), (4, 4))]
    mean = sum(linear) / 4
    expected = math.sqrt(sum((x - mean) ** 2 for x in linear) / 3) / 3
    assert found["value"] == pytest.approx(ratio, abs=1e-6)
    assert found["std"] == pytest.approx(expected, abs=1e-6)


def test_null_share_shows_a_broken_join() -> None:
    """Единицы без значения в проверке — чаще всего неверный join, и их видно сразу."""
    result = QueryResult(columns=("units", "filled", "value", "std"), rows=((4, 2, 0.5, 0.1),))

    found = check.aggregates(None, result)

    assert found["null_share"] == 0.5
    assert found["units"] == 4


def test_units_without_any_value_give_no_value() -> None:
    result = QueryResult(columns=("units", "filled", "value", "std"), rows=((4, 0, None, None),))

    found = check.aggregates(None, result)

    assert found["null_share"] == 1.0
    assert "value" not in found


def test_unknown_columns_do_not_become_a_metric_value() -> None:
    """Выдумывать значение по первой числовой колонке опаснее, чем не показать."""
    result = QueryResult(columns=("orders_total",), rows=((42,),))

    found = check.aggregates(None, result)

    assert "value" not in found
    assert found["rows"] == 1


async def test_worker_task_runs_the_check_and_counts_aggregates(
    db: AsyncSession,
    settings: Settings,
    make_company: MakeCompany,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """В хранилище ходит воркер: api оценивает и ставит задачу `catalog.run_check`."""
    created = await make_company()
    version = await metric_with_sql(db, settings, created, sql=VALUE_SQL)

    verdict = await check.check_metric_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        version_id=version.id,
        request=check.CheckRequest(),
        settings=settings,
    )
    await db.commit()

    use_sessions(sessions)
    try:
        status = await run_check(query_run_id=str(verdict.run.id))
    finally:
        use_sessions(None)

    assert status == QueryStatus.DONE
    await db.refresh(verdict.run)
    assert verdict.run.result_aggregates["units"] == 5000
