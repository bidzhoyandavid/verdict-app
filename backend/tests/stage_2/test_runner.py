"""Исполнитель запросов: порядок guard → оценка → лимит → подтверждение → факт.

Контрольный набор этапа 2: «запрос с превышением лимита не выполняется без
подтверждения; запрос на запись отклоняется до отправки в базу; у каждого
запроса есть QueryRun с оценкой и фактом» (ТЗ 17.4, правило 15.1).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import (
    WAREHOUSE_DATABASE,
    WAREHOUSE_PASSWORD,
    WAREHOUSE_PG_HOST,
    WAREHOUSE_PG_PORT,
    MakeCompany,
)
from verdict.config import Settings
from verdict.core.errors import ConflictError, NotFoundError
from verdict.modules.audit.models import AuditLog
from verdict.modules.warehouse import runner, service
from verdict.modules.warehouse.models import (
    Connection,
    Driver,
    QueryRun,
    QuerySource,
    QueryStatus,
)
from verdict.modules.warehouse.service import ConnectionCheck, ConnectionDraft, TableChoice
from verdict.modules.warehouse.tasks import run_query
from verdict.worker import use_sessions

pytestmark = pytest.mark.stage_2

PASSED = ConnectionCheck(ok=True, read_only=True, server_version="16", schemas=1, tables=3)


async def warehouse_connection(
    db: AsyncSession, settings: Settings, company_id: uuid.UUID, *, visible: bool = True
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
    if visible:
        await service.set_visible_tables(
            db,
            company_id=company_id,
            actor_id=None,
            connection_id=connection.id,
            tables=[
                TableChoice("shop", "orders"),
                TableChoice("shop", "users", ("email", "phone")),
            ],
        )
    await db.commit()
    return connection


async def test_reading_query_is_estimated_and_runs(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql="SELECT count(*) FROM shop.orders",
        source=QuerySource.METRIC_CHECK,
        settings=settings,
    )
    await db.commit()

    assert verdict.may_run
    assert verdict.run.status == QueryStatus.ESTIMATED
    assert verdict.run.estimate_rows is not None
    assert not verdict.run.over_limit

    executed = await runner.execute(db, run_id=verdict.run.id, settings=settings)
    await db.commit()

    assert executed.run.status == QueryStatus.DONE
    assert executed.run.result_rows == 1
    assert executed.run.elapsed_ms is not None
    assert executed.result is not None
    assert executed.result.rows[0][0] == 5000


async def test_write_is_refused_before_the_warehouse(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql="DELETE FROM shop.orders",
        source=QuerySource.ASSISTANT,
        settings=settings,
    )
    await db.commit()

    assert verdict.run.status == QueryStatus.REFUSED
    # DELETE — не SELECT: guard отказывает ещё на корне дерева.
    assert verdict.run.error_code == "sql_not_select"
    # Оценки нет: до хранилища запрос не дошёл.
    assert verdict.run.estimate_rows is None


async def test_invisible_table_is_refused(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        sql="SELECT count(*) FROM shop.experiment_assignment",
        source=QuerySource.ANALYSIS,
        settings=settings,
    )
    await db.commit()
    assert verdict.run.error_code == "sql_table_not_visible"


async def test_excluded_column_is_refused(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        sql="SELECT email FROM shop.users",
        source=QuerySource.ASSISTANT,
        settings=settings,
    )
    await db.commit()
    assert verdict.run.error_code == "sql_column_excluded"


async def test_connection_without_visible_tables_is_refused(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id, visible=False)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        sql="SELECT count(*) FROM shop.orders",
        source=QuerySource.ASSISTANT,
        settings=settings,
    )
    await db.commit()
    assert verdict.run.error_code == "no_visible_tables"


async def test_query_over_the_limit_waits_for_a_human(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)
    await service.set_limits(
        db,
        company_id=company.company.id,
        actor_id=None,
        timeout_seconds=30,
        max_result_rows=1000,
        max_scanned_bytes=1024,
        max_check_bytes=1024,
        max_scanned_rows=10,
    )
    await db.commit()

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql="SELECT id FROM shop.orders",
        source=QuerySource.METRIC_CHECK,
        settings=settings,
    )
    await db.commit()

    assert verdict.needs_confirmation
    assert verdict.run.status == QueryStatus.NEEDS_CONFIRMATION
    assert verdict.run.over_limit
    assert verdict.run.estimate_details["exceeded"]["scanned_rows"] > 10

    # Без подтверждения запрос не выполняется, даже если задача поставлена.
    with pytest.raises(ConflictError) as error:
        await runner.execute(db, run_id=verdict.run.id, settings=settings)
    assert error.value.code == "query_not_confirmed"

    confirmed = await runner.confirm(
        db,
        company_id=company.company.id,
        confirmed_by=company.owner.id,
        run_id=verdict.run.id,
    )
    await db.commit()
    assert confirmed.status == QueryStatus.CONFIRMED
    assert confirmed.confirmed_by == company.owner.id
    assert confirmed.confirmed_at is not None

    executed = await runner.execute(db, run_id=verdict.run.id, settings=settings)
    await db.commit()
    assert executed.run.status == QueryStatus.DONE


async def test_human_can_refuse_to_pay(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)
    await service.set_limits(
        db,
        company_id=company.company.id,
        actor_id=None,
        timeout_seconds=30,
        max_result_rows=1000,
        max_scanned_bytes=1024,
        max_check_bytes=1024,
        max_scanned_rows=10,
    )
    await db.commit()

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql="SELECT id FROM shop.orders",
        source=QuerySource.METRIC_CHECK,
        settings=settings,
    )
    refused = await runner.refuse(
        db, company_id=company.company.id, actor_id=company.owner.id, run_id=verdict.run.id
    )
    await db.commit()

    assert refused.status == QueryStatus.REFUSED
    assert refused.error_code == "refused_by_human"
    with pytest.raises(ConflictError):
        await runner.execute(db, run_id=verdict.run.id, settings=settings)


async def test_result_is_cut_to_the_limit_and_marked(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)
    await service.set_limits(
        db,
        company_id=company.company.id,
        actor_id=None,
        timeout_seconds=30,
        max_result_rows=5,
        max_scanned_bytes=20 * 1024**3,
        max_check_bytes=1024**3,
        max_scanned_rows=50_000_000,
    )
    await db.commit()

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        sql="SELECT id FROM shop.orders",
        source=QuerySource.ASSISTANT,
        settings=settings,
    )
    executed = await runner.execute(db, run_id=verdict.run.id, settings=settings)
    await db.commit()

    assert executed.run.result_rows == 5
    assert executed.run.result_truncated


async def test_journal_keeps_no_data_rows(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """В QueryRun — SQL, оценка и факт; строк ответа там нет (ТЗ 9)."""
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)

    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        sql="SELECT sum(amount) FROM shop.orders",
        source=QuerySource.ANALYSIS,
        settings=settings,
    )
    executed = await runner.execute(db, run_id=verdict.run.id, settings=settings)
    await db.commit()
    assert executed.result is not None
    answer = str(executed.result.rows[0][0])

    stored = await db.scalar(select(QueryRun).where(QueryRun.id == verdict.run.id))
    assert stored is not None
    # Колонки под данные нет вовсе, и ответ не просочился в оценку или ошибку.
    stored_columns = {column.name for column in QueryRun.__table__.columns}
    assert not {"rows", "result", "data"} & stored_columns
    written = f"{stored.sql}{stored.estimate_details}{stored.error_detail}"
    assert answer not in written
    assert stored.result_rows == 1


async def test_run_of_another_company_is_not_found(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    mine, alien = await make_company(), await make_company()
    connection = await warehouse_connection(db, settings, alien.company.id)
    verdict = await runner.plan(
        db,
        company_id=alien.company.id,
        actor_id=None,
        connection_id=connection.id,
        sql="SELECT count(*) FROM shop.orders",
        source=QuerySource.ANALYSIS,
        settings=settings,
    )
    await db.commit()

    with pytest.raises(NotFoundError):
        await runner.get_run(db, company_id=mine.company.id, run_id=verdict.run.id)


async def test_confirmation_is_recorded_in_the_company_journal(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)
    await service.set_limits(
        db,
        company_id=company.company.id,
        actor_id=None,
        timeout_seconds=30,
        max_result_rows=1000,
        max_scanned_bytes=1024,
        max_check_bytes=1024,
        max_scanned_rows=10,
    )
    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
        sql="SELECT id FROM shop.orders",
        source=QuerySource.METRIC_CHECK,
        settings=settings,
    )
    await runner.confirm(
        db,
        company_id=company.company.id,
        confirmed_by=company.owner.id,
        run_id=verdict.run.id,
    )
    await db.commit()

    actions = list(
        (
            await db.scalars(
                select(AuditLog.action)
                .where(AuditLog.object_id == verdict.run.id)
                .order_by(AuditLog.created_at)
            )
        ).all()
    )
    assert actions == [
        "warehouse.query.needs_confirmation",
        "warehouse.query.confirmed",
    ]


async def test_worker_task_runs_the_query(
    db: AsyncSession,
    settings: Settings,
    make_company: MakeCompany,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Запрос выполняет воркер, а не api (tech-spec 4)."""
    company = await make_company()
    connection = await warehouse_connection(db, settings, company.company.id)
    verdict = await runner.plan(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        sql="SELECT count(*) FROM shop.orders",
        source=QuerySource.METRIC_CHECK,
        settings=settings,
    )
    await db.commit()

    use_sessions(sessions)
    try:
        status = await run_query(query_run_id=str(verdict.run.id))
    finally:
        use_sessions(None)

    assert status == QueryStatus.DONE
    await db.refresh(verdict.run)
    assert verdict.run.result_rows == 1
