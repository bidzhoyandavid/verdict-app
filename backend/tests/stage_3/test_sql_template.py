"""Шаблон SQL: разбор параметров, подстановка и путь через исполнителя.

Контрольный набор этапа 3: значения уходят в хранилище параметрами драйвера,
а не склейкой строк; неизвестный параметр отклоняется до обращения к базе;
таблица назначений проходит через `sqlguard` наравне с остальными.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import (
    WAREHOUSE_DATABASE,
    WAREHOUSE_PASSWORD,
    WAREHOUSE_PG_HOST,
    WAREHOUSE_PG_PORT,
    MakeCompany,
)
from verdict.config import Settings
from verdict.modules.warehouse import runner, service, template
from verdict.modules.warehouse.models import Connection, Driver, QuerySource, QueryStatus
from verdict.modules.warehouse.service import ConnectionCheck, ConnectionDraft, TableChoice
from verdict.modules.warehouse.template import TemplateError

pytestmark = pytest.mark.stage_3

PASSED = ConnectionCheck(ok=True, read_only=True, server_version="16", schemas=1, tables=3)

METRIC_SQL = (
    "SELECT count(*) AS units FROM shop.orders WHERE created_at >= {start} AND created_at < {end}"
)
EXPOSURE_SQL = (
    "SELECT a.variant, count(*) AS units FROM {exposure} AS a "
    "WHERE a.experiment = {experiment} GROUP BY a.variant"
)

START = datetime(2026, 12, 1, tzinfo=UTC)
END = datetime(2026, 12, 8, tzinfo=UTC)


async def demo_connection(
    db: AsyncSession, settings: Settings, company_id: uuid.UUID
) -> Connection:
    connection = await service.create_connection(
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
    await service.set_visible_tables(
        db,
        company_id=company_id,
        actor_id=None,
        connection_id=connection.id,
        tables=[
            TableChoice("shop", "orders"),
            TableChoice("shop", "experiment_assignment"),
        ],
    )
    await db.commit()
    return connection


def test_params_are_found_in_order() -> None:
    assert template.find_params(METRIC_SQL) == ("start", "end")
    assert template.find_params(EXPOSURE_SQL) == ("exposure", "experiment")
    assert template.find_params("SELECT 1") == ()


def test_unknown_param_is_refused() -> None:
    with pytest.raises(TemplateError) as error:
        template.find_params("SELECT * FROM t WHERE id = {customer_id}")
    assert error.value.code == "template_unknown_param"
    assert error.value.details["param"] == "customer_id"


def test_clickhouse_braces_are_not_our_placeholders() -> None:
    """`{name:Type}` — синтаксис самого ClickHouse: двоеточие его выдаёт."""
    assert template.find_params("SELECT {x:UInt8}") == ()


@pytest.mark.parametrize(
    ("driver", "expected"),
    [
        (Driver.POSTGRES, "%(start)s"),
        (Driver.CLICKHOUSE, "{start:DateTime}"),
        (Driver.BIGQUERY, "@start"),
    ],
)
def test_value_becomes_a_driver_placeholder(driver: Driver, expected: str) -> None:
    rendered = template.render(METRIC_SQL, driver=driver, values={"start": START, "end": END})

    assert expected in rendered.sql
    assert "{start}" not in rendered.sql
    assert rendered.params == {"start": START, "end": END}
    # В тексте запроса значения нет: его подставит драйвер.
    assert "2026-12-01" not in rendered.sql


def test_guard_text_carries_literals_instead_of_placeholders() -> None:
    """Разбирается текст с литералами: `%(start)s` не разберёт ни один диалект."""
    rendered = template.render(
        METRIC_SQL, driver=Driver.POSTGRES, values={"start": START, "end": END}
    )

    assert "'2026-12-01 00:00:00+00:00'" in rendered.sql_for_guard
    assert "%(" not in rendered.sql_for_guard


def test_missing_value_is_refused() -> None:
    with pytest.raises(TemplateError) as error:
        template.render(METRIC_SQL, driver=Driver.POSTGRES, values={"start": START})
    assert error.value.code == "template_value_missing"
    assert error.value.details["params"] == ["end"]


def test_exposure_table_is_quoted_and_gets_the_default_schema() -> None:
    rendered = template.render(
        EXPOSURE_SQL,
        driver=Driver.POSTGRES,
        values={"exposure": "experiment_assignment", "experiment": "checkout-2026"},
        default_schema="shop",
    )

    assert '"shop"."experiment_assignment"' in rendered.sql
    # Идентификатор уходит в текст, значение — параметром: это разные вещи.
    assert rendered.params == {"experiment": "checkout-2026"}


def test_sql_in_the_exposure_name_is_refused() -> None:
    """Имя таблицы параметром не связать, поэтому оно проверяется как имя."""
    with pytest.raises(TemplateError) as error:
        template.render(
            EXPOSURE_SQL,
            driver=Driver.POSTGRES,
            values={"exposure": "orders; DROP TABLE users", "experiment": "x"},
        )
    assert error.value.code == "template_bad_identifier"


def test_long_value_is_refused() -> None:
    with pytest.raises(TemplateError) as error:
        template.render(
            EXPOSURE_SQL,
            driver=Driver.POSTGRES,
            values={"exposure": "shop.experiment_assignment", "experiment": "x" * 201},
        )
    assert error.value.code == "template_bad_value"


def test_values_survive_the_journal() -> None:
    """Воркер читает значения из `query_run`, а не получает объекты в задаче."""
    encoded = template.encode({"start": START, "experiment": "checkout-2026"})

    assert encoded == {"start": START.isoformat(), "experiment": "checkout-2026"}
    assert template.decode(encoded) == {"start": START, "experiment": "checkout-2026"}


async def test_template_query_runs_with_bound_values(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Сквозь исполнителя: шаблон → guard → оценка → выполнение с параметрами."""
    company = await make_company()
    connection = await demo_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql=METRIC_SQL,
        source=QuerySource.METRIC_CHECK,
        settings=settings,
        values={"start": datetime(2020, 1, 1, tzinfo=UTC), "end": datetime(2030, 1, 1, tzinfo=UTC)},
    )
    await db.commit()

    assert verdict.may_run
    assert verdict.run.status == QueryStatus.ESTIMATED
    # В журнале лежит шаблон с местозаполнителями и значения отдельно.
    assert "%(start)s" in verdict.run.sql
    assert verdict.run.params == {
        "start": "2020-01-01T00:00:00+00:00",
        "end": "2030-01-01T00:00:00+00:00",
    }

    executed = await runner.execute(db, run_id=verdict.run.id, settings=settings)
    await db.commit()

    assert executed.run.status == QueryStatus.DONE
    assert executed.result is not None
    assert executed.result.rows[0][0] == 5000


async def test_exposure_table_goes_through_the_guard(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Подставленная таблица проверяется наравне с написанными руками."""
    company = await make_company()
    connection = await demo_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql=EXPOSURE_SQL,
        source=QuerySource.METRIC_CHECK,
        settings=settings,
        values={"exposure": "shop.users", "experiment": "checkout-2026"},
    )
    await db.commit()

    assert verdict.run.status == QueryStatus.REFUSED
    assert verdict.run.error_code == "sql_table_not_visible"
    # До хранилища запрос не дошёл: оценки нет.
    assert verdict.run.estimate_rows is None


async def test_unknown_param_is_refused_before_the_warehouse(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await demo_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql="SELECT count(*) FROM shop.orders WHERE user_id = {customer_id}",
        source=QuerySource.METRIC_CHECK,
        settings=settings,
    )
    await db.commit()

    assert verdict.run.status == QueryStatus.REFUSED
    assert verdict.run.error_code == "template_unknown_param"
    assert verdict.run.estimate_rows is None


async def test_experiment_id_cannot_inject_sql(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Идентификатор теста — значение: кавычка в нём остаётся данными.

    Со склейкой строк этот же ввод закрыл бы литерал и дописал свой запрос;
    через параметр драйвера он просто не находит назначений.
    """
    company = await make_company()
    connection = await demo_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql=EXPOSURE_SQL,
        source=QuerySource.METRIC_CHECK,
        settings=settings,
        values={
            "exposure": "shop.experiment_assignment",
            "experiment": "x' OR '1'='1",
        },
    )
    await db.commit()

    assert verdict.may_run
    executed = await runner.execute(db, run_id=verdict.run.id, settings=settings)
    await db.commit()

    assert executed.run.status == QueryStatus.DONE
    assert executed.result is not None
    # Ни одной строки: такого теста в витрине нет, а «OR 1=1» осталось текстом.
    assert executed.result.rows == ()
