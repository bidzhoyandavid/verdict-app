"""Общее для API-тестов этапа 4: компания с тремя ролями, команды и метрика.

Подготовка одна на оба набора (тесты и чат ассистента) — различают их
проверки, а не фикстуры.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import PASSWORD, MakeCompany, MakeUser, csrf
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft
from verdict.modules.org import service as org
from verdict.modules.org.models import Role, User

API = "/api/v1"


@dataclass
class Fixture:
    company_id: uuid.UUID
    owner: User
    analyst: User
    product: User
    team_id: uuid.UUID
    other_team_id: uuid.UUID
    metric_id: uuid.UUID


async def sign_in(api: AsyncClient, user: User) -> None:
    response = await api.post(f"{API}/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200, response.text


@pytest.fixture
async def people(db: AsyncSession, make_company: MakeCompany, make_user: MakeUser) -> Fixture:
    created = await make_company()
    company_id = created.company.id
    owner = await make_user(company_id=company_id, role=Role.OWNER)
    analyst = await make_user(company_id=company_id, role=Role.ANALYST)
    product = await make_user(company_id=company_id, role=Role.PRODUCT)
    await db.commit()

    team = await org.create_team(
        db,
        company_id=company_id,
        name="Рост",
        description="Рост выручки",
        approver_ids=[analyst.id],
        actor_id=owner.id,
    )
    other = await org.create_team(
        db,
        company_id=company_id,
        name="Платежи",
        description="Оплата",
        approver_ids=[analyst.id],
        actor_id=owner.id,
    )
    await org.set_team_members(
        db, company_id=company_id, team_id=team.id, user_ids=[product.id], actor_id=owner.id
    )
    metric = await catalog.create_metric(
        db,
        company_id=company_id,
        actor_id=analyst.id,
        draft=MetricDraft(
            name="Конверсия в заказ",
            unit=MetricUnit.USER,
            metric_type=MetricType.PROPORTION,
            direction=MetricDirection.UP,
            definition="Доля пользователей с заказом",
        ),
    )
    await db.commit()
    return Fixture(
        company_id=company_id,
        owner=owner,
        analyst=analyst,
        product=product,
        team_id=team.id,
        other_team_id=other.id,
        metric_id=metric.id,
    )


def form(people: Fixture, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": f"Новая кнопка {uuid.uuid4().hex[-6:]}",
        "team_id": str(people.team_id),
        "change": "Кнопка оплаты становится зелёной",
        "hypothesis": "Зелёная заметнее, заказов больше",
        "audience": "Все пользователи",
        "platform": "ios",
        "primary_metric_id": str(people.metric_id),
    }
    payload.update(overrides)
    return payload


async def make_test(api: AsyncClient, people: Fixture, **overrides: Any) -> dict[str, Any]:
    response = await api.post(f"{API}/tests", json=form(people, **overrides), headers=csrf(api))
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def in_design(api: AsyncClient, people: Fixture, **overrides: Any) -> dict[str, Any]:
    created = await make_test(api, people, **overrides)
    response = await api.post(f"{API}/tests/{created['id']}/design", headers=csrf(api))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body
