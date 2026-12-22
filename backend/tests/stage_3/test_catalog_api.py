"""API каталога метрик (этап 3, шаг 4).

Два обязательных набора на каждый эндпоинт (CLAUDE.md): права ролей из матрицы
раздела 16 и изоляция компаний. Плюс главное про проверку на данных: строк
ответа в API нет, только оценка, структура и агрегаты.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany, MakeUser, csrf
from tests.stage_3.conftest import API, Fixture, run_pending_check, sign_in
from verdict.config import Settings
from verdict.modules.org.models import Role
from verdict.modules.warehouse.models import Connection

pytestmark = pytest.mark.stage_3

UNITS_SQL = (
    "SELECT id AS unit_id, 1 AS value FROM shop.orders "
    "WHERE created_at >= {start} AND created_at < {end}"
)


def metric_payload(name: str = "Конверсия в заказ") -> dict[str, Any]:
    return {
        "name": name,
        "unit": "user",
        "metric_type": "proportion",
        "direction": "up",
        "definition": "Доля пользователей, сделавших заказ",
        "aliases": ["CR", "конверсия"],
    }


async def create_metric(api: AsyncClient, name: str = "Конверсия в заказ") -> dict[str, Any]:
    response = await api.post(
        f"{API}/catalog/metrics", json=metric_payload(name), headers=csrf(api)
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def add_version(
    api: AsyncClient, metric_id: str, connection: Connection, sql: str = UNITS_SQL
) -> dict[str, Any]:
    response = await api.post(
        f"{API}/catalog/metrics/{metric_id}/versions",
        json={"sql": sql, "connection_id": str(connection.id)},
        headers=csrf(api),
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_metric_is_created_and_listed_with_its_sql_status(
    api: AsyncClient, people: Fixture
) -> None:
    await sign_in(api, people.analyst)
    created = await create_metric(api)

    assert created["status"] == "active"
    assert created["sql_status"] == "no_sql"
    assert created["aliases"] == ["CR", "конверсия"]

    listed = await api.get(f"{API}/catalog/metrics")
    assert listed.status_code == 200, listed.text
    names = {metric["name"] for metric in listed.json()["metrics"]}
    assert names == {"Конверсия в заказ"}


async def test_new_version_moves_the_metric_to_needs_check(
    api: AsyncClient, people: Fixture
) -> None:
    await sign_in(api, people.analyst)
    metric = await create_metric(api)
    version = await add_version(api, metric["id"], people.connection)

    assert version["number"] == 1
    # Параметры шаблона определил разбор, а не форма.
    assert version["params"] == ["start", "end"]

    card = await api.get(f"{API}/catalog/metrics/{metric['id']}")
    assert card.json()["sql_status"] == "needs_check"
    assert card.json()["version_count"] == 1


async def test_product_only_proposes_and_cannot_change(api: AsyncClient, people: Fixture) -> None:
    """Раздел 16: продакт — «Предлагать», менять каталог не может."""
    await sign_in(api, people.product)
    proposed = await create_metric(api, "Метрика продакта")
    assert proposed["status"] == "proposed"

    changed = await api.patch(
        f"{API}/catalog/metrics/{proposed['id']}",
        json=metric_payload("Переименована"),
        headers=csrf(api),
    )
    assert changed.status_code == 403

    version = await api.post(
        f"{API}/catalog/metrics/{proposed['id']}/versions",
        json={"sql": UNITS_SQL, "connection_id": str(people.connection.id)},
        headers=csrf(api),
    )
    assert version.status_code == 403


async def test_owner_accepts_the_proposal(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    proposed = await create_metric(api, "Метрика продакта")

    await sign_in(api, people.owner)
    accepted = await api.post(f"{API}/catalog/metrics/{proposed['id']}/accept", headers=csrf(api))
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "active"


async def test_archived_metric_leaves_the_list(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.analyst)
    metric = await create_metric(api)

    archived = await api.post(f"{API}/catalog/metrics/{metric['id']}/archive", headers=csrf(api))
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "archived"
    assert archived.json()["archived_at"] is not None

    listed = await api.get(f"{API}/catalog/metrics")
    assert listed.json()["metrics"] == []
    with_archived = await api.get(f"{API}/catalog/metrics", params={"include_archived": True})
    assert len(with_archived.json()["metrics"]) == 1


async def test_check_returns_the_estimate_then_aggregates(
    api: AsyncClient, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """S4b-2 в два шага: сначала оценка, потом итог от воркера."""
    await sign_in(api, people.analyst)
    metric = await create_metric(api)
    version = await add_version(api, metric["id"], people.connection)

    started = await api.post(
        f"{API}/catalog/versions/{version['id']}/checks", json={}, headers=csrf(api)
    )
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["status"] == "estimated"
    assert body["estimate_rows"] is not None
    assert body["needs_confirmation"] is False
    assert body["result_aggregates"] == {}

    finished = await run_pending_check(api, sessions, body["id"])
    assert finished["status"] == "done"
    assert finished["result_aggregates"]["units"] == 5000
    # Колонки — обёртки агрегатов: строки на единицу хранилище не покидают.
    assert [column["name"] for column in finished["result_shape"]["columns"]] == [
        "units",
        "filled",
        "value",
        "std",
    ]
    # Строк данных в ответе нет — только их число (ТЗ 9).
    assert "rows" not in finished or finished.get("result_rows") == 1


async def test_sql_is_verified_by_the_analyst_only_after_a_check(
    api: AsyncClient, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(api, people.analyst)
    metric = await create_metric(api)
    version = await add_version(api, metric["id"], people.connection)

    too_early = await api.post(f"{API}/catalog/versions/{version['id']}/verify", headers=csrf(api))
    assert too_early.status_code == 409
    assert too_early.json()["code"] == "version_not_checked"

    started = await api.post(
        f"{API}/catalog/versions/{version['id']}/checks", json={}, headers=csrf(api)
    )
    await run_pending_check(api, sessions, started.json()["id"])

    verified = await api.post(f"{API}/catalog/versions/{version['id']}/verify", headers=csrf(api))
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified_at"] is not None

    card = await api.get(f"{API}/catalog/metrics/{metric['id']}")
    assert card.json()["sql_status"] == "verified"


async def test_owner_cannot_verify_sql(
    api: AsyncClient, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Раздел 16: у владельца в строке «отметить проверенным» прочерк."""
    await sign_in(api, people.analyst)
    metric = await create_metric(api)
    version = await add_version(api, metric["id"], people.connection)
    started = await api.post(
        f"{API}/catalog/versions/{version['id']}/checks", json={}, headers=csrf(api)
    )
    await run_pending_check(api, sessions, started.json()["id"])

    await sign_in(api, people.owner)
    refused = await api.post(f"{API}/catalog/versions/{version['id']}/verify", headers=csrf(api))
    assert refused.status_code == 403


async def test_check_asks_for_the_experiment_id(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.analyst)
    metric = await create_metric(api)
    version = await add_version(
        api,
        metric["id"],
        people.connection,
        sql="SELECT user_id AS unit_id, 1 AS value FROM shop.experiment_assignment "
        "WHERE experiment = {experiment}",
    )

    started = await api.post(
        f"{API}/catalog/versions/{version['id']}/checks", json={}, headers=csrf(api)
    )
    assert started.status_code == 409
    assert started.json()["code"] == "check_needs_experiment"


async def test_unknown_param_is_refused_on_save(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.analyst)
    metric = await create_metric(api)

    response = await api.post(
        f"{API}/catalog/metrics/{metric['id']}/versions",
        json={
            "sql": "SELECT id AS unit_id, 1 AS value FROM shop.orders "
            "WHERE user_id = {customer_id}",
            "connection_id": str(people.connection.id),
        },
        headers=csrf(api),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "template_unknown_param"


async def test_product_sees_the_catalog(api: AsyncClient, people: Fixture) -> None:
    """Смотреть каталог может всякий: ассистент и продакт работают по нему."""
    await sign_in(api, people.analyst)
    await create_metric(api)

    await sign_in(api, people.product)
    listed = await api.get(f"{API}/catalog/metrics")
    assert listed.status_code == 200
    assert len(listed.json()["metrics"]) == 1


async def test_metric_of_another_company_is_invisible(
    api: AsyncClient,
    db: AsyncSession,
    settings: Settings,
    people: Fixture,
    make_company: MakeCompany,
    make_user: MakeUser,
) -> None:
    await sign_in(api, people.analyst)
    metric = await create_metric(api)
    version = await add_version(api, metric["id"], people.connection)

    stranger_company = await make_company()
    stranger = await make_user(company_id=stranger_company.company.id, role=Role.ANALYST)
    await db.commit()
    await sign_in(api, stranger)

    assert (await api.get(f"{API}/catalog/metrics")).json()["metrics"] == []
    assert (await api.get(f"{API}/catalog/metrics/{metric['id']}")).status_code == 404
    checked = await api.post(
        f"{API}/catalog/versions/{version['id']}/checks", json={}, headers=csrf(api)
    )
    assert checked.status_code == 404
    verified = await api.post(f"{API}/catalog/versions/{version['id']}/verify", headers=csrf(api))
    assert verified.status_code == 404


async def test_anonymous_sees_nothing(api: AsyncClient, people: Fixture) -> None:
    assert (await api.get(f"{API}/catalog/metrics")).status_code == 401
    assert (
        await api.post(f"{API}/catalog/metrics", json=metric_payload(), headers=csrf(api))
    ).status_code == 401
