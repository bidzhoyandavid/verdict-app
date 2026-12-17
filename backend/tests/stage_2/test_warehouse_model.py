"""Модель подключений: секреты, видимые таблицы, лимиты, изоляция компаний (D2–D7)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeCompany
from verdict.config import Settings
from verdict.core.errors import AppError, ConflictError, NotFoundError
from verdict.modules.audit.models import AuditLog
from verdict.modules.org.models import Role
from verdict.modules.org.permissions import MATRIX, Permission
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.models import Connection, ConnectionStatus, Driver, VisibleTable
from verdict.modules.warehouse.service import ConnectionCheck, ConnectionDraft, TableChoice

pytestmark = pytest.mark.stage_2

PASSED = ConnectionCheck(ok=True, read_only=True, server_version="16.4", schemas=2, tables=11)


def draft(name: str = "Витрина", driver: Driver = Driver.POSTGRES) -> ConnectionDraft:
    return ConnectionDraft(
        name=name,
        driver=driver,
        host="warehouse.example.com",
        database="analytics",
        username="verdict_ro",
    )


async def make_connection(
    db: AsyncSession,
    settings: Settings,
    company_id: uuid.UUID,
    *,
    actor_id: uuid.UUID | None = None,
    name: str = "Витрина",
    secret: str = "p@ssw0rd",
) -> Connection:
    connection = await warehouse.create_connection(
        db,
        company_id=company_id,
        actor_id=actor_id,
        draft=draft(name),
        secret=secret,
        check=PASSED,
        settings=settings,
    )
    await db.commit()
    return connection


async def test_secret_is_encrypted_at_rest(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await make_connection(db, settings, company.company.id, secret="p@ssw0rd")

    stored = await db.scalar(
        select(Connection.secret_encrypted).where(Connection.id == connection.id)
    )
    assert stored
    assert "p@ssw0rd" not in stored
    assert warehouse.read_secret(connection, settings) == "p@ssw0rd"


async def test_default_port_filled_by_driver(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await make_connection(db, settings, company.company.id)
    assert connection.port == 5432


async def test_untested_connection_is_not_saved(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    with pytest.raises(AppError) as error:
        await warehouse.create_connection(
            db,
            company_id=company.company.id,
            actor_id=None,
            draft=draft(),
            secret="p@ssw0rd",
            check=ConnectionCheck(ok=False, read_only=True),
            settings=settings,
        )
    assert error.value.code == "connection_not_tested"


async def test_writable_user_is_not_saved(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """S3: если у пользователя есть права на запись, подключение сохранить нельзя."""
    company = await make_company()
    with pytest.raises(AppError) as error:
        await warehouse.create_connection(
            db,
            company_id=company.company.id,
            actor_id=None,
            draft=draft(),
            secret="p@ssw0rd",
            check=ConnectionCheck(ok=True, read_only=False),
            settings=settings,
        )
    assert error.value.code == "connection_writable"


async def test_connection_without_secret_is_not_saved(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    with pytest.raises(AppError) as error:
        await warehouse.create_connection(
            db,
            company_id=company.company.id,
            actor_id=None,
            draft=draft(),
            secret="",
            check=PASSED,
            settings=settings,
        )
    assert error.value.code == "secret_required"


async def test_name_unique_per_company_case_insensitive(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    first, second = await make_company(), await make_company()
    await make_connection(db, settings, first.company.id, name="Витрина")

    with pytest.raises(ConflictError):
        await make_connection(db, settings, first.company.id, name="витрина")
    # В другой компании то же название разрешено.
    await make_connection(db, settings, second.company.id, name="Витрина")


async def test_update_keeps_secret_when_not_given(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await make_connection(db, settings, company.company.id, secret="p@ssw0rd")

    await warehouse.update_connection(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        draft=ConnectionDraft(
            name="Витрина",
            driver=Driver.POSTGRES,
            host="warehouse-2.example.com",
            database="analytics",
            username="verdict_ro",
        ),
        check=PASSED,
        settings=settings,
    )
    await db.commit()

    assert connection.host == "warehouse-2.example.com"
    assert warehouse.read_secret(connection, settings) == "p@ssw0rd"


async def test_revoke_wipes_secret_and_blocks_use(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await make_connection(db, settings, company.company.id)

    await warehouse.revoke_connection(
        db, company_id=company.company.id, actor_id=None, connection_id=connection.id
    )
    await db.commit()

    assert connection.status == ConnectionStatus.REVOKED
    assert connection.secret_encrypted == ""
    assert connection.revoked_at is not None
    with pytest.raises(ConflictError):
        warehouse.read_secret(connection, settings)
    # Отозванное подключение больше не правят и не настраивают.
    with pytest.raises(ConflictError):
        await warehouse.set_visible_tables(
            db,
            company_id=company.company.id,
            actor_id=None,
            connection_id=connection.id,
            tables=[TableChoice("public", "events")],
        )


async def test_connection_of_another_company_is_not_found(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    mine, alien = await make_company(), await make_company()
    alien_connection = await make_connection(db, settings, alien.company.id)

    with pytest.raises(NotFoundError):
        await warehouse.get_connection(
            db, company_id=mine.company.id, connection_id=alien_connection.id
        )
    assert await warehouse.list_connections(db, mine.company.id) == []


async def test_visible_tables_replace_whole_list(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await make_connection(db, settings, company.company.id)

    await warehouse.set_visible_tables(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        tables=[
            TableChoice("public", "events", ("email", "phone", "")),
            TableChoice("public", "orders"),
            # Дубль того же выбора список не ломает.
            TableChoice("public", "orders"),
        ],
    )
    await db.commit()

    rows = await warehouse.visible_tables(
        db, company_id=company.company.id, connection_id=connection.id
    )
    assert [(row.schema_name, row.table_name) for row in rows] == [
        ("public", "events"),
        ("public", "orders"),
    ]
    assert rows[0].excluded_columns == ["email", "phone"]

    await warehouse.set_visible_tables(
        db,
        company_id=company.company.id,
        actor_id=None,
        connection_id=connection.id,
        tables=[TableChoice("public", "orders")],
    )
    await db.commit()
    rows = await warehouse.visible_tables(
        db, company_id=company.company.id, connection_id=connection.id
    )
    assert [row.table_name for row in rows] == ["orders"]


async def test_visible_table_cannot_point_to_another_company(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Изоляция держится базой: составной ключ (connection_id, company_id)."""
    mine, alien = await make_company(), await make_company()
    connection = await make_connection(db, settings, mine.company.id)

    db.add(
        VisibleTable(
            connection_id=connection.id,
            company_id=alien.company.id,
            schema_name="public",
            table_name="events",
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


async def test_limits_have_defaults_and_range(db: AsyncSession, make_company: MakeCompany) -> None:
    company = await make_company()
    limits = await warehouse.limits(db, company.company.id)
    assert limits.timeout_seconds == 30
    assert limits.max_result_rows == 10_000

    updated = await warehouse.set_limits(
        db,
        company_id=company.company.id,
        actor_id=None,
        timeout_seconds=60,
        max_result_rows=5_000,
        max_scanned_bytes=1024**3,
        max_check_bytes=1024**2,
        max_scanned_rows=1_000_000,
    )
    await db.commit()
    assert updated.timeout_seconds == 60

    for bad in (
        {"timeout_seconds": 0},
        {"timeout_seconds": 3601},
        {"max_result_rows": 0},
        {"max_result_rows": 1_000_001},
        {"max_scanned_bytes": 0},
        {"max_check_bytes": -1},
        {"max_scanned_rows": 0},
    ):
        with pytest.raises(AppError) as error:
            await warehouse.set_limits(
                db,
                company_id=company.company.id,
                actor_id=None,
                **{
                    "timeout_seconds": 30,
                    "max_result_rows": 1000,
                    "max_scanned_bytes": 1024,
                    "max_check_bytes": 1024,
                    "max_scanned_rows": 1024,
                    **bad,
                },
            )
        assert error.value.code == "limits_out_of_range"


async def test_revoked_connection_cannot_keep_secret_in_database(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    """Проверка базы: «отозвано» и секрет одновременно не хранятся."""
    company = await make_company()
    connection = await make_connection(db, settings, company.company.id)

    with pytest.raises(DBAPIError):
        await db.execute(
            text(
                "UPDATE warehouse_connection SET status = 'revoked', revoked_at = now() "
                "WHERE id = :id"
            ),
            {"id": connection.id},
        )
    await db.rollback()


async def test_audit_records_actions_without_secrets(
    db: AsyncSession, settings: Settings, make_company: MakeCompany
) -> None:
    company = await make_company()
    connection = await make_connection(
        db, settings, company.company.id, actor_id=company.owner.id, secret="p@ssw0rd"
    )
    await warehouse.revoke_connection(
        db,
        company_id=company.company.id,
        actor_id=company.owner.id,
        connection_id=connection.id,
    )
    await db.commit()

    entries = list(
        (
            await db.scalars(
                select(AuditLog)
                .where(AuditLog.object_id == connection.id)
                .order_by(AuditLog.created_at)
            )
        ).all()
    )
    actions = [entry.action for entry in entries]
    assert actions == ["warehouse.connection.created", "warehouse.connection.revoked"]
    assert "p@ssw0rd" not in str([entry.details for entry in entries])


def test_connection_rights_follow_matrix() -> None:
    """Раздел 16: подключения ведут владелец и аналитик, продакт только смотрит."""
    assert MATRIX[Permission.MANAGE_CONNECTIONS] == frozenset({Role.OWNER, Role.ANALYST})
