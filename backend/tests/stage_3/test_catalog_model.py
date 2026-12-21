"""Модель каталога: версии append-only, статус SQL, изоляция компаний (M1–M4, N11)."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeCompany
from tests.stage_2.test_warehouse_model import make_connection
from verdict.config import Settings
from verdict.core.errors import ConflictError, NotFoundError
from verdict.modules.audit.models import AuditLog
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import (
    CatalogStatus,
    MetricDirection,
    MetricType,
    MetricUnit,
    MetricVersion,
    SqlStatus,
)
from verdict.modules.catalog.service import MetricDraft, SqlDraft
from verdict.modules.org.models import Role
from verdict.modules.org.permissions import MATRIX, Permission

pytestmark = pytest.mark.stage_3

CONVERSION_SQL = (
    "SELECT user_id AS unit_id, 1 AS value FROM shop.orders "
    "WHERE created_at BETWEEN {start} AND {end} GROUP BY user_id"
)
OTHER_SQL = "SELECT id AS unit_id, 1 AS value FROM shop.orders"


def metric_draft(name: str = "Конверсия в заказ") -> MetricDraft:
    return MetricDraft(
        name=name,
        unit=MetricUnit.USER,
        metric_type=MetricType.PROPORTION,
        direction=MetricDirection.UP,
        definition="Доля пользователей, сделавших заказ",
        aliases=["CR", "конверсия", " CR "],
    )


async def test_metric_keeps_aliases_without_duplicates(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    metric = await catalog.create_metric(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        draft=metric_draft(),
    )
    await db.commit()

    assert metric.aliases == ["CR", "конверсия"]
    assert metric.status == CatalogStatus.ACTIVE


async def test_metric_name_is_unique_per_company(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    await db.commit()

    with pytest.raises(ConflictError) as error:
        await catalog.create_metric(
            db,
            company_id=created.company.id,
            actor_id=None,
            draft=metric_draft("конверсия в заказ"),
        )
    assert error.value.code == "metric_name_taken"


async def test_same_name_in_another_company_is_fine(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    first = await make_company()
    second = await make_company()
    await catalog.create_metric(
        db, company_id=first.company.id, actor_id=None, draft=metric_draft()
    )
    await catalog.create_metric(
        db, company_id=second.company.id, actor_id=None, draft=metric_draft()
    )
    await db.commit()


async def test_metric_of_another_company_is_not_found(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    first = await make_company()
    second = await make_company()
    metric = await catalog.create_metric(
        db, company_id=first.company.id, actor_id=None, draft=metric_draft()
    )
    await db.commit()

    with pytest.raises(NotFoundError):
        await catalog.get_metric(db, company_id=second.company.id, metric_id=metric.id)


async def test_sql_status_follows_versions(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """S4: «нет SQL» → «нужна проверка»; проверенной считается последняя версия."""
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    await db.commit()
    assert catalog.sql_status([]) == SqlStatus.NO_SQL

    first = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        metric_id=metric.id,
        draft=SqlDraft(sql=CONVERSION_SQL, connection_id=connection.id),
    )
    await db.commit()
    assert catalog.sql_status([first]) == SqlStatus.NEEDS_CHECK

    first.verified_by = created.owner.id
    first.verified_at = text("now()")  # type: ignore[assignment]
    await db.commit()
    await db.refresh(first)
    assert catalog.sql_status([first]) == SqlStatus.VERIFIED

    second = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        metric_id=metric.id,
        draft=SqlDraft(sql=OTHER_SQL, connection_id=connection.id),
    )
    await db.commit()
    # Правка проверенного SQL возвращает метрику в «нужна проверка» (правило 15.2),
    # а прежняя версия остаётся проверенной.
    assert catalog.sql_status([first, second]) == SqlStatus.NEEDS_CHECK
    assert first.verified_at is not None
    assert second.number == 2


async def test_version_numbers_grow_and_old_sql_is_untouched(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    for sql in (CONVERSION_SQL, OTHER_SQL):
        await catalog.add_metric_version(
            db,
            company_id=created.company.id,
            actor_id=None,
            metric_id=metric.id,
            draft=SqlDraft(sql=sql, connection_id=connection.id),
        )
    await db.commit()

    versions = (
        await db.scalars(
            select(MetricVersion)
            .where(MetricVersion.metric_id == metric.id)
            .order_by(MetricVersion.number)
        )
    ).all()
    assert [version.number for version in versions] == [1, 2]
    assert versions[0].sql == CONVERSION_SQL
    assert versions[0].dialect == connection.driver


async def test_same_sql_does_not_create_a_version(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=None,
        metric_id=metric.id,
        draft=SqlDraft(sql=CONVERSION_SQL, connection_id=connection.id),
    )
    await db.commit()

    with pytest.raises(ConflictError) as error:
        await catalog.add_metric_version(
            db,
            company_id=created.company.id,
            actor_id=None,
            metric_id=metric.id,
            draft=SqlDraft(sql=f"  {CONVERSION_SQL}  ", connection_id=connection.id),
        )
    assert error.value.code == "sql_unchanged"


async def test_version_sql_cannot_be_updated_in_the_database(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Версии append-only: правку запрещает база, а не только сервис (правило 15.2)."""
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    version = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=None,
        metric_id=metric.id,
        draft=SqlDraft(sql=CONVERSION_SQL, connection_id=connection.id),
    )
    await db.commit()

    with pytest.raises(DBAPIError, match="append-only"):
        async with db.begin_nested():
            await db.execute(
                text("UPDATE metric_version SET sql = 'SELECT 1' WHERE id = :id"),
                {"id": version.id},
            )
    with pytest.raises(DBAPIError, match="append-only"):
        async with db.begin_nested():
            await db.execute(
                text("UPDATE metric_version SET number = 7 WHERE id = :id"), {"id": version.id}
            )


async def test_verified_signature_can_still_be_written(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Триггер держит SQL, но не мешает поставить подпись аналитика."""
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    version = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=None,
        metric_id=metric.id,
        draft=SqlDraft(sql=CONVERSION_SQL, connection_id=connection.id),
    )
    await db.commit()

    await db.execute(
        text("UPDATE metric_version SET verified_by = :user, verified_at = now() WHERE id = :id"),
        {"user": created.owner.id, "id": version.id},
    )
    await db.commit()


async def test_verified_half_signature_is_refused(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    version = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=None,
        metric_id=metric.id,
        draft=SqlDraft(sql=CONVERSION_SQL, connection_id=connection.id),
    )
    await db.commit()

    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            await db.execute(
                text("UPDATE metric_version SET verified_at = now() WHERE id = :id"),
                {"id": version.id},
            )


async def test_version_needs_a_dialect_without_connection(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    await db.commit()

    with pytest.raises(ConflictError) as error:
        await catalog.add_metric_version(
            db,
            company_id=created.company.id,
            actor_id=None,
            metric_id=metric.id,
            draft=SqlDraft(sql=CONVERSION_SQL),
        )
    assert error.value.code == "dialect_required"

    # Без подключения SQL написать можно, если диалект выбран явно (S4).
    version = await catalog.add_metric_version(
        db,
        company_id=created.company.id,
        actor_id=None,
        metric_id=metric.id,
        draft=SqlDraft(sql=CONVERSION_SQL, dialect="postgres"),
    )
    await db.commit()
    assert version.connection_id is None


async def test_version_of_another_company_connection_is_not_found(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    first = await make_company()
    second = await make_company()
    other_connection = await make_connection(db, settings, second.company.id)
    metric = await catalog.create_metric(
        db, company_id=first.company.id, actor_id=None, draft=metric_draft()
    )
    await db.commit()

    with pytest.raises(NotFoundError):
        await catalog.add_metric_version(
            db,
            company_id=first.company.id,
            actor_id=None,
            metric_id=metric.id,
            draft=SqlDraft(sql=CONVERSION_SQL, connection_id=other_connection.id),
        )


async def test_archived_metric_cannot_change(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=None, draft=metric_draft()
    )
    await catalog.archive(db, company_id=created.company.id, actor_id=None, item=metric)
    await db.commit()

    assert metric.archived_at is not None
    with pytest.raises(ConflictError) as error:
        await catalog.add_metric_version(
            db,
            company_id=created.company.id,
            actor_id=None,
            metric_id=metric.id,
            draft=SqlDraft(sql=CONVERSION_SQL, connection_id=connection.id),
        )
    assert error.value.code == "catalog_archived"


async def test_product_proposal_waits_for_approval(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    """Продакт предлагает, владелец или аналитик принимает (раздел 16)."""
    created = await make_company()
    metric = await catalog.create_metric(
        db,
        company_id=created.company.id,
        actor_id=None,
        draft=metric_draft(),
        proposed=True,
    )
    await db.commit()
    assert metric.status == CatalogStatus.PROPOSED

    await catalog.accept(db, company_id=created.company.id, actor_id=created.owner.id, item=metric)
    await db.commit()
    assert metric.status == CatalogStatus.ACTIVE

    with pytest.raises(ConflictError) as error:
        await catalog.accept(
            db, company_id=created.company.id, actor_id=created.owner.id, item=metric
        )
    assert error.value.code == "catalog_not_proposed"


async def test_example_is_created_with_its_first_version(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    example, version = await catalog.create_example(
        db,
        company_id=created.company.id,
        actor_id=created.owner.id,
        title="Связать пользователя с группой теста",
        connection_id=connection.id,
        when_to_use="Когда нужно сопоставить события с назначением в вариант",
        sql="SELECT user_id, variant FROM shop.assignments",
    )
    await db.commit()

    assert version.number == 1
    assert version.dialect == connection.driver
    assert example.status == CatalogStatus.ACTIVE
    # Таблицы определил разбор запроса, а не автор формы (шаг 5).
    assert version.tables == ["shop.assignments"]


async def test_example_new_version_keeps_the_old_one(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    example, first = await catalog.create_example(
        db,
        company_id=created.company.id,
        actor_id=None,
        title="Выручка по вариантам",
        connection_id=connection.id,
        when_to_use="Когда считаем деньги",
        sql="SELECT variant, sum(amount) FROM shop.orders GROUP BY variant",
    )
    await db.commit()

    second = await catalog.add_example_version(
        db,
        company_id=created.company.id,
        actor_id=None,
        example_id=example.id,
        when_to_use="Когда считаем деньги без возвратов",
        sql=(
            "SELECT variant, sum(amount) FROM shop.orders "
            "WHERE status <> 'refunded' GROUP BY variant"
        ),
    )
    await db.commit()

    assert (first.number, second.number) == (1, 2)
    assert "refunded" not in first.sql


async def test_example_title_is_unique_per_company(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    await catalog.create_example(
        db,
        company_id=created.company.id,
        actor_id=None,
        title="Выручка",
        connection_id=connection.id,
        when_to_use="Когда считаем деньги",
        sql="SELECT 1",
    )
    await db.commit()

    with pytest.raises(ConflictError) as error:
        await catalog.create_example(
            db,
            company_id=created.company.id,
            actor_id=None,
            title="выручка",
            connection_id=connection.id,
            when_to_use="Ещё раз",
            sql="SELECT 2",
        )
    assert error.value.code == "example_title_taken"


async def test_example_version_is_append_only_in_the_database(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    created = await make_company()
    connection = await make_connection(db, settings, created.company.id)
    _, version = await catalog.create_example(
        db,
        company_id=created.company.id,
        actor_id=None,
        title="Выручка",
        connection_id=connection.id,
        when_to_use="Когда считаем деньги",
        sql="SELECT 1",
    )
    await db.commit()

    with pytest.raises(DBAPIError, match="append-only"):
        async with db.begin_nested():
            await db.execute(
                text("UPDATE query_example_version SET sql = 'SELECT 2' WHERE id = :id"),
                {"id": version.id},
            )


async def test_catalog_changes_are_in_the_audit_log(
    db: AsyncSession, make_company: MakeCompany
) -> None:
    created = await make_company()
    metric = await catalog.create_metric(
        db, company_id=created.company.id, actor_id=created.owner.id, draft=metric_draft()
    )
    await db.commit()

    actions = (
        await db.scalars(select(AuditLog.action).where(AuditLog.company_id == created.company.id))
    ).all()
    assert "catalog.metric.created" in actions
    assert metric.id is not None


def test_only_analyst_may_verify_sql() -> None:
    """Раздел 16: «Отмечать SQL проверенным» — только аналитик."""
    assert MATRIX[Permission.VERIFY_CATALOG_SQL] == frozenset({Role.ANALYST})
    assert MATRIX[Permission.MANAGE_CATALOG] == frozenset({Role.OWNER, Role.ANALYST})
    assert MATRIX[Permission.PROPOSE_CATALOG] == frozenset({Role.PRODUCT})
