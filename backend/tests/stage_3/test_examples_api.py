"""API библиотеки примеров запросов (этап 3, шаг 5).

Права ролей из матрицы раздела 16 и изоляция компаний — на каждый эндпоинт
(CLAUDE.md). Плюс главное про примеры: таблицы определяет разбор, версии
append-only, разницу считает сервер.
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

pytestmark = pytest.mark.stage_3

JOIN_SQL = (
    "SELECT a.variant, count(*) AS units FROM shop.experiment_assignment AS a "
    "JOIN shop.orders AS o ON o.user_id = a.user_id GROUP BY a.variant"
)
SECOND_SQL = (
    "SELECT a.variant, count(*) AS units FROM shop.experiment_assignment AS a "
    "JOIN shop.orders AS o ON o.user_id = a.user_id "
    "WHERE a.experiment = {experiment} GROUP BY a.variant"
)


def example_payload(
    connection_id: str, title: str = "Связать заказы с группой теста", sql: str = JOIN_SQL
) -> dict[str, Any]:
    return {
        "title": title,
        "connection_id": connection_id,
        "when_to_use": "Когда нужно сопоставить события с назначением в вариант",
        "sql": sql,
    }


async def create_example(api: AsyncClient, people: Fixture, **kwargs: Any) -> dict[str, Any]:
    response = await api.post(
        f"{API}/catalog/examples",
        json=example_payload(str(people.connection.id), **kwargs),
        headers=csrf(api),
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_tables_are_detected_by_parsing(api: AsyncClient, people: Fixture) -> None:
    """S5b: таблицы определяются автоматически, а не вводятся руками."""
    await sign_in(api, people.analyst)
    example = await create_example(api, people)

    assert example["status"] == "active"
    assert example["tables"] == ["shop.experiment_assignment", "shop.orders"]
    assert example["versions"][0]["dialect"] == people.connection.driver
    assert example["sql_status"] == "needs_check"


async def test_exposure_placeholder_is_not_a_table(api: AsyncClient, people: Fixture) -> None:
    """`{exposure}` выбирают при проверке, поэтому в список таблиц он не идёт."""
    await sign_in(api, people.analyst)
    example = await create_example(
        api,
        people,
        title="Назначения из указанной таблицы",
        sql="SELECT variant, count(*) AS units FROM {exposure} GROUP BY variant",
    )

    assert example["tables"] == []
    assert example["versions"][0]["params"] == ["exposure"]


async def test_write_query_is_refused_on_save(api: AsyncClient, people: Fixture) -> None:
    """Пример — только SELECT (S5b): отказ приходит при сохранении."""
    await sign_in(api, people.analyst)
    response = await api.post(
        f"{API}/catalog/examples",
        json=example_payload(
            str(people.connection.id), title="Плохой", sql="DELETE FROM shop.orders"
        ),
        headers=csrf(api),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "sql_not_select"


async def test_new_version_keeps_the_old_one_and_shows_the_diff(
    api: AsyncClient, people: Fixture
) -> None:
    await sign_in(api, people.analyst)
    example = await create_example(api, people)

    second = await api.post(
        f"{API}/catalog/examples/{example['id']}/versions",
        json={"when_to_use": "Когда нужен разрез по варианту теста", "sql": SECOND_SQL},
        headers=csrf(api),
    )
    assert second.status_code == 201, second.text
    assert second.json()["number"] == 2
    assert second.json()["params"] == ["experiment"]

    card = await api.get(f"{API}/catalog/examples/{example['id']}")
    assert card.json()["version_count"] == 2
    # Версии от новой к старой; прежний SQL не тронут.
    assert card.json()["versions"][1]["sql"] == JOIN_SQL

    diff = await api.get(
        f"{API}/catalog/examples/{example['id']}/versions/{second.json()['id']}/diff"
    )
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["compared_to_number"] == 1
    assert any(line.startswith("+") for line in body["sql_diff"])
    assert any(line.startswith("-") for line in body["sql_diff"])
    assert body["when_to_use_diff"] != []


async def test_first_version_has_nothing_to_compare_with(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.analyst)
    example = await create_example(api, people)

    diff = await api.get(
        f"{API}/catalog/examples/{example['id']}/versions/{example['versions'][0]['id']}/diff"
    )

    assert diff.json()["compared_to"] is None
    assert any(line.startswith("+") for line in diff.json()["sql_diff"])


async def test_same_sql_does_not_create_a_version(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.analyst)
    example = await create_example(api, people)

    again = await api.post(
        f"{API}/catalog/examples/{example['id']}/versions",
        json={
            "when_to_use": example["versions"][0]["when_to_use"],
            "sql": example["versions"][0]["sql"],
        },
        headers=csrf(api),
    )

    assert again.status_code == 409
    assert again.json()["code"] == "sql_unchanged"


async def test_product_proposes_and_analyst_accepts(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    proposed = await create_example(api, people, title="Пример продакта")
    assert proposed["status"] == "proposed"

    await sign_in(api, people.analyst)
    accepted = await api.post(f"{API}/catalog/examples/{proposed['id']}/accept", headers=csrf(api))
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "active"


async def test_declined_proposal_goes_to_the_archive(api: AsyncClient, people: Fixture) -> None:
    """Отклонённое — след работы: оно в архиве, а не удалено."""
    await sign_in(api, people.product)
    proposed = await create_example(api, people, title="Пример продакта")

    await sign_in(api, people.owner)
    declined = await api.post(
        f"{API}/catalog/examples/{proposed['id']}/decline",
        json={"reason": "Дублирует существующий пример"},
        headers=csrf(api),
    )
    assert declined.status_code == 200, declined.text
    assert declined.json()["status"] == "archived"
    assert declined.json()["archived_at"] is not None

    listed = await api.get(f"{API}/catalog/examples")
    assert listed.json()["examples"] == []


async def test_proposal_entry_point_keeps_its_origin(api: AsyncClient, people: Fixture) -> None:
    """Точка входа M4: исправленный в тесте запрос приходит с пометкой, откуда он."""
    await sign_in(api, people.product)
    response = await api.post(
        f"{API}/catalog/examples/proposals",
        json={
            **example_payload(str(people.connection.id), title="Из исправления в тесте"),
            "origin": {"test_id": "demo-42", "step": "analysis"},
        },
        headers=csrf(api),
    )

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "proposed"
    assert response.json()["origin"] == {"test_id": "demo-42", "step": "analysis"}


async def test_product_cannot_change_or_accept(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.analyst)
    example = await create_example(api, people)

    await sign_in(api, people.product)
    renamed = await api.patch(
        f"{API}/catalog/examples/{example['id']}",
        json={"title": "Переименован продактом"},
        headers=csrf(api),
    )
    assert renamed.status_code == 403
    version = await api.post(
        f"{API}/catalog/examples/{example['id']}/versions",
        json={"when_to_use": "Иначе", "sql": SECOND_SQL},
        headers=csrf(api),
    )
    assert version.status_code == 403
    accepted = await api.post(f"{API}/catalog/examples/{example['id']}/accept", headers=csrf(api))
    assert accepted.status_code == 403


async def test_example_check_and_signature(
    api: AsyncClient, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Проверка примера идёт тем же путём, что у метрики, и подписывает аналитик."""
    await sign_in(api, people.analyst)
    example = await create_example(api, people)
    version_id = example["versions"][0]["id"]

    started = await api.post(
        f"{API}/catalog/example-versions/{version_id}/checks", json={}, headers=csrf(api)
    )
    assert started.status_code == 202, started.text
    assert started.json()["object_type"] == "query_example_version"

    finished = await run_pending_check(api, sessions, started.json()["id"])
    assert finished["status"] == "done"
    # Агрегатов метрики у примера нет, но структура ответа есть.
    assert [column["name"] for column in finished["result_shape"]["columns"]] == [
        "variant",
        "units",
    ]

    verified = await api.post(
        f"{API}/catalog/example-versions/{version_id}/verify", headers=csrf(api)
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified_at"] is not None

    card = await api.get(f"{API}/catalog/examples/{example['id']}")
    assert card.json()["sql_status"] == "verified"


async def test_owner_cannot_verify_an_example(
    api: AsyncClient, people: Fixture, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(api, people.analyst)
    example = await create_example(api, people)
    version_id = example["versions"][0]["id"]
    started = await api.post(
        f"{API}/catalog/example-versions/{version_id}/checks", json={}, headers=csrf(api)
    )
    await run_pending_check(api, sessions, started.json()["id"])

    await sign_in(api, people.owner)
    refused = await api.post(
        f"{API}/catalog/example-versions/{version_id}/verify", headers=csrf(api)
    )
    assert refused.status_code == 403


async def test_example_of_another_company_is_invisible(
    api: AsyncClient,
    db: AsyncSession,
    settings: Settings,
    people: Fixture,
    make_company: MakeCompany,
    make_user: MakeUser,
) -> None:
    await sign_in(api, people.analyst)
    example = await create_example(api, people)
    version_id = example["versions"][0]["id"]

    stranger_company = await make_company()
    stranger = await make_user(company_id=stranger_company.company.id, role=Role.ANALYST)
    await db.commit()
    await sign_in(api, stranger)

    assert (await api.get(f"{API}/catalog/examples")).json()["examples"] == []
    assert (await api.get(f"{API}/catalog/examples/{example['id']}")).status_code == 404
    checked = await api.post(
        f"{API}/catalog/example-versions/{version_id}/checks", json={}, headers=csrf(api)
    )
    assert checked.status_code == 404
    diff = await api.get(f"{API}/catalog/examples/{example['id']}/versions/{version_id}/diff")
    assert diff.status_code == 404
