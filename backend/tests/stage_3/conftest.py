"""Общее для тестов API каталога: компания с тремя ролями и демо-витрина.

Фикстура одна на оба набора (метрики и примеры): их различают проверки, а не
подготовка — компания, три роли и подключение к демо-витрине нужны обоим.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import (
    PASSWORD,
    WAREHOUSE_DATABASE,
    WAREHOUSE_PASSWORD,
    WAREHOUSE_PG_HOST,
    WAREHOUSE_PG_PORT,
    MakeCompany,
    MakeUser,
)
from verdict.config import Settings
from verdict.modules.catalog.tasks import run_check
from verdict.modules.org.models import Role, User
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.models import Connection, Driver
from verdict.modules.warehouse.service import ConnectionCheck, ConnectionDraft, TableChoice
from verdict.worker import use_sessions

API = "/api/v1"
PASSED = ConnectionCheck(ok=True, read_only=True, server_version="16", schemas=1, tables=3)


@dataclass
class Fixture:
    company_id: uuid.UUID
    owner: User
    analyst: User
    product: User
    connection: Connection


async def sign_in(api: AsyncClient, user: User) -> None:
    response = await api.post(f"{API}/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200, response.text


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


@pytest.fixture
async def people(
    db: AsyncSession, settings: Settings, make_company: MakeCompany, make_user: MakeUser
) -> Fixture:
    created = await make_company()
    owner = await make_user(company_id=created.company.id, role=Role.OWNER)
    analyst = await make_user(company_id=created.company.id, role=Role.ANALYST)
    product = await make_user(company_id=created.company.id, role=Role.PRODUCT)
    await db.commit()
    connection = await demo_connection(db, settings, created.company.id)
    return Fixture(
        company_id=created.company.id,
        owner=owner,
        analyst=analyst,
        product=product,
        connection=connection,
    )


async def run_pending_check(
    api: AsyncClient, sessions: async_sessionmaker[AsyncSession], run_id: str
) -> dict[str, Any]:
    """Проверка идёт задачей воркера: в тесте выполняем её руками."""
    use_sessions(sessions)
    try:
        await run_check(query_run_id=run_id)
    finally:
        use_sessions(None)
    response = await api.get(f"{API}/catalog/checks/{run_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body
