"""API подключений к хранилищу (этап 2, шаг 6).

Два обязательных набора на каждый эндпоинт (CLAUDE.md): права ролей из матрицы
раздела 16 и изоляция компаний. Плюс главное про секреты: наружу не выходят.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import (
    PASSWORD,
    WAREHOUSE_DATABASE,
    WAREHOUSE_PASSWORD,
    WAREHOUSE_PG_HOST,
    WAREHOUSE_PG_PORT,
    MakeCompany,
    MakeUser,
    csrf,
)
from verdict.config import Settings
from verdict.modules.org.models import Role, User
from verdict.modules.warehouse import service
from verdict.modules.warehouse.models import Connection, Driver
from verdict.modules.warehouse.service import ConnectionCheck, ConnectionDraft
from verdict.modules.warehouse.tasks import test_connection as run_connection_check
from verdict.worker import use_sessions

pytestmark = pytest.mark.stage_2

API = "/api/v1"
SECRET = WAREHOUSE_PASSWORD


@dataclass
class Fixture:
    company_id: uuid.UUID
    owner: User
    analyst: User
    product: User


async def sign_in(api: AsyncClient, user: User) -> None:
    response = await api.post(f"{API}/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200, response.text


@pytest.fixture
async def people(db: AsyncSession, make_company: MakeCompany, make_user: MakeUser) -> Fixture:
    created = await make_company()
    owner = await make_user(company_id=created.company.id, role=Role.OWNER)
    analyst = await make_user(company_id=created.company.id, role=Role.ANALYST)
    product = await make_user(company_id=created.company.id, role=Role.PRODUCT)
    await db.commit()
    return Fixture(company_id=created.company.id, owner=owner, analyst=analyst, product=product)


def connection_payload(secret: str = SECRET) -> dict[str, object]:
    return {
        "driver": Driver.POSTGRES.value,
        "host": WAREHOUSE_PG_HOST,
        "port": WAREHOUSE_PG_PORT,
        "database": WAREHOUSE_DATABASE,
        "username": "verdict_ro",
        "secret": secret,
    }


async def run_pending_check(
    api: AsyncClient, sessions: async_sessionmaker[AsyncSession], check_id: str
) -> dict[str, Any]:
    """Тест ставится задачей: в тесте её выполняем вручную и читаем результат."""
    use_sessions(sessions)
    try:
        await run_connection_check(check_id=check_id)
    finally:
        use_sessions(None)
    response = await api.get(f"{API}/warehouse/checks/{check_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def saved_connection(db: AsyncSession, settings: Settings, fixture: Fixture) -> Connection:
    connection = await service.create_connection(
        db,
        company_id=fixture.company_id,
        actor_id=fixture.owner.id,
        draft=ConnectionDraft(
            name="Витрина",
            driver=Driver.POSTGRES,
            host=WAREHOUSE_PG_HOST,
            port=WAREHOUSE_PG_PORT,
            database=WAREHOUSE_DATABASE,
            username="verdict_ro",
        ),
        secret=SECRET,
        check=ConnectionCheck(ok=True, read_only=True, server_version="16", schemas=1, tables=3),
        settings=settings,
    )
    await db.commit()
    return connection


async def test_check_runs_in_the_worker_and_returns_the_catalog(
    api: AsyncClient, db: AsyncSession, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """api только ставит задачу: ответ 202, результат появляется после воркера."""
    await sign_in(api, people.owner)
    started = await api.post(
        f"{API}/warehouse/checks", json=connection_payload(), headers=csrf(api)
    )
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "pending"
    assert started.json()["report"]["catalog"] == []

    report = await run_pending_check(api, sessions, started.json()["id"])
    assert report["status"] == "done"
    assert report["report"]["ok"] is True
    assert report["report"]["read_only"] is True
    catalog = report["report"]["catalog"]
    assert {table["table"] for table in catalog} >= {"orders", "users"}
    assert any(column["name"] == "email" for table in catalog for column in table["columns"])


async def test_connection_is_saved_from_a_passed_check(
    api: AsyncClient, db: AsyncSession, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(api, people.analyst)
    started = await api.post(
        f"{API}/warehouse/checks", json=connection_payload(), headers=csrf(api)
    )
    check_id = started.json()["id"]
    await run_pending_check(api, sessions, check_id)

    created = await api.post(
        f"{API}/warehouse/connections",
        json={"name": "Витрина", "check_id": check_id},
        headers=csrf(api),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["test_ok"] is True
    assert body["status"] == "active"
    # Секрета нет ни в одном поле ответа.
    assert SECRET not in created.text

    # Каталог теста остаётся при подключении: по нему выбирают видимые таблицы.
    catalog = body["test_report"]["catalog"]
    assert {table["table"] for table in catalog} >= {"orders", "users"}

    listed = await api.get(f"{API}/warehouse/connections")
    assert [item["name"] for item in listed.json()["connections"]] == ["Витрина"]
    assert SECRET not in listed.text


async def test_connection_without_a_passed_check_is_refused(
    api: AsyncClient, db: AsyncSession, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Правило 15.2: сохранить можно только проверенное подключение."""
    await sign_in(api, people.owner)
    payload = connection_payload(secret="wrong password")
    started = await api.post(f"{API}/warehouse/checks", json=payload, headers=csrf(api))
    check_id = started.json()["id"]
    report = await run_pending_check(api, sessions, check_id)
    assert report["status"] == "failed"
    assert report["report"]["error"] == "warehouse_auth_failed"

    created = await api.post(
        f"{API}/warehouse/connections",
        json={"name": "Витрина", "check_id": check_id},
        headers=csrf(api),
    )
    assert created.status_code == 422
    assert created.json()["code"] == "connection_not_tested"


async def test_visible_tables_and_limits_round_trip(
    api: AsyncClient, db: AsyncSession, settings: Settings, people: Fixture
) -> None:
    await sign_in(api, people.owner)
    connection = await saved_connection(db, settings, people)

    put = await api.put(
        f"{API}/warehouse/connections/{connection.id}/tables",
        json={
            "tables": [
                {"schema": "shop", "table": "orders", "excluded_columns": []},
                {"schema": "shop", "table": "users", "excluded_columns": ["email"]},
            ]
        },
        headers=csrf(api),
    )
    assert put.status_code == 200, put.text
    assert [table["table"] for table in put.json()["tables"]] == ["orders", "users"]

    # Список заменяется целиком: что не прислали — больше не видно.
    again = await api.put(
        f"{API}/warehouse/connections/{connection.id}/tables",
        json={"tables": [{"schema": "shop", "table": "orders", "excluded_columns": []}]},
        headers=csrf(api),
    )
    assert [table["table"] for table in again.json()["tables"]] == ["orders"]

    limits = await api.put(
        f"{API}/warehouse/limits",
        json={
            "timeout_seconds": 60,
            "max_result_rows": 5000,
            "max_scanned_rows": 1_000_000,
            "max_scanned_bytes": 1024**3,
            "max_check_bytes": 1024**2,
        },
        headers=csrf(api),
    )
    assert limits.status_code == 200, limits.text
    read = await api.get(f"{API}/warehouse/limits")
    assert read.json()["max_scanned_rows"] == 1_000_000


async def test_revoke_clears_the_secret(
    api: AsyncClient, db: AsyncSession, settings: Settings, people: Fixture
) -> None:
    await sign_in(api, people.owner)
    connection = await saved_connection(db, settings, people)

    revoked = await api.post(
        f"{API}/warehouse/connections/{connection.id}/revoke", headers=csrf(api)
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"

    stored = await db.scalar(select(Connection).where(Connection.id == connection.id))
    assert stored is not None
    await db.refresh(stored)
    assert stored.secret_encrypted == ""


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/warehouse/checks", {"driver": "postgres"}),
        ("POST", "/warehouse/connections", {"name": "x", "check_id": str(uuid.uuid4())}),
        ("PATCH", "/warehouse/connections/{id}", {"name": "x", "check_id": str(uuid.uuid4())}),
        ("POST", "/warehouse/connections/{id}/revoke", None),
        ("PUT", "/warehouse/connections/{id}/tables", {"tables": []}),
        ("PUT", "/warehouse/limits", None),
    ],
)
async def test_product_may_not_change_connections(
    api: AsyncClient,
    db: AsyncSession,
    settings: Settings,
    people: Fixture,
    method: str,
    path: str,
    body: dict[str, object] | None,
) -> None:
    """Матрица раздела 16: connections.manage — владелец и аналитик."""
    connection = await saved_connection(db, settings, people)
    await sign_in(api, people.product)
    payload = (
        body
        if body is not None
        else {
            "timeout_seconds": 60,
            "max_result_rows": 10,
            "max_scanned_rows": 10,
            "max_scanned_bytes": 10,
            "max_check_bytes": 10,
        }
    )
    response = await api.request(
        method,
        f"{API}{path.format(id=connection.id)}",
        json=payload,
        headers=csrf(api),
    )
    assert response.status_code == 403, response.text


async def test_product_sees_connections_but_not_secrets(
    api: AsyncClient, db: AsyncSession, settings: Settings, people: Fixture
) -> None:
    connection = await saved_connection(db, settings, people)
    await sign_in(api, people.product)

    listed = await api.get(f"{API}/warehouse/connections")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["connections"]] == [str(connection.id)]
    assert SECRET not in listed.text
    # Отчёты тестов — часть настроек подключения, их смотреть нельзя.
    assert (await api.get(f"{API}/warehouse/checks/{uuid.uuid4()}")).status_code == 403


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/warehouse/connections/{id}"),
        ("PATCH", "/warehouse/connections/{id}"),
        ("POST", "/warehouse/connections/{id}/revoke"),
        ("GET", "/warehouse/connections/{id}/tables"),
        ("PUT", "/warehouse/connections/{id}/tables"),
    ],
)
async def test_connection_of_another_company_is_not_found(
    api: AsyncClient,
    db: AsyncSession,
    settings: Settings,
    people: Fixture,
    make_company: MakeCompany,
    make_user: MakeUser,
    method: str,
    path: str,
) -> None:
    """Изоляция компаний: чужое подключение не найдено, а не запрещено."""
    alien = await make_company()
    alien_owner = await make_user(company_id=alien.company.id, role=Role.OWNER)
    alien_connection = await saved_connection(
        db,
        settings,
        Fixture(
            company_id=alien.company.id,
            owner=alien_owner,
            analyst=alien_owner,
            product=alien_owner,
        ),
    )
    await sign_in(api, people.owner)

    response = await api.request(
        method,
        f"{API}{path.format(id=alien_connection.id)}",
        json={"name": "x", "check_id": str(uuid.uuid4()), "tables": []},
        headers=csrf(api),
    )
    assert response.status_code == 404, response.text


async def test_check_of_another_company_is_not_found(
    api: AsyncClient, db: AsyncSession, people: Fixture, make_user: MakeUser
) -> None:
    await sign_in(api, people.owner)
    started = await api.post(
        f"{API}/warehouse/checks", json=connection_payload(), headers=csrf(api)
    )
    check_id = started.json()["id"]

    alien = await make_user(role=Role.OWNER)
    await db.commit()
    await api.post(f"{API}/auth/logout", headers=csrf(api))
    await sign_in(api, alien)
    assert (await api.get(f"{API}/warehouse/checks/{check_id}")).status_code == 404


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/warehouse/connections"),
        ("POST", "/warehouse/checks"),
        ("GET", "/warehouse/limits"),
        ("PUT", "/warehouse/limits"),
    ],
)
async def test_every_endpoint_requires_sign_in(api: AsyncClient, method: str, path: str) -> None:
    response = await api.request(method, f"{API}{path}", json={}, headers=csrf(api))
    assert response.status_code == 401
