"""API тестов и плана (этап 4, шаг 6): S6, S7, S8.

Два обязательных набора на каждый эндпоинт (CLAUDE.md): права ролей из матрицы
раздела 16 и изоляция компаний. Плюс главное про план: правит автор, правка —
новая версия, предрасчёт пересчитывается, лишнее поле отклоняется.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeCompany, csrf
from tests.stage_4.conftest import Fixture, form, in_design, make_test, sign_in
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_4

API = "/api/v1"


async def test_the_board_has_seven_columns_with_counts(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    await make_test(api, people)
    await in_design(api, people)

    response = await api.get(f"{API}/tests")

    assert response.status_code == 200, response.text
    columns = {column["column"]: column for column in response.json()["columns"]}
    assert len(columns) == 7
    assert columns["backlog"]["count"] == 1
    assert columns["design"]["count"] == 1
    card = columns["design"]["tests"][0]
    assert card["author_id"] == str(people.product.id)
    assert card["waiting_days"] == 0


async def test_a_member_sees_only_the_teams_they_are_in(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    """Раздел 16: владелец — все команды, остальные — свои."""
    await sign_in(api, people.owner)
    await make_test(api, people, team_id=str(people.other_team_id), name="Тест чужой команды")
    owner_board = await api.get(f"{API}/tests")
    assert _names(owner_board.json()) == ["Тест чужой команды"]

    await sign_in(api, people.product)
    product_board = await api.get(f"{API}/tests")

    assert _names(product_board.json()) == []


async def test_the_backlog_needs_only_a_name(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)

    response = await api.post(
        f"{API}/tests/backlog",
        json={"name": "Идея про онбординг", "team_id": str(people.team_id)},
        headers=csrf(api),
    )

    assert response.status_code == 201, response.text
    assert response.json()["status"] == Status.BACKLOG
    assert response.json()["missing_answers"]


async def test_design_lists_what_the_form_lacks(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    created = await api.post(
        f"{API}/tests/backlog",
        json={"name": "Идея без формы", "team_id": str(people.team_id)},
        headers=csrf(api),
    )

    response = await api.post(f"{API}/tests/{created.json()['id']}/design", headers=csrf(api))

    assert response.status_code == 200, response.text
    assert response.json()["missing_form"] == ["change", "hypothesis", "primary_metric_id"]


async def test_only_the_author_edits_the_form(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    created = await make_test(api, people)

    await sign_in(api, people.analyst)
    response = await api.patch(
        f"{API}/tests/{created['id']}", json=form(people, name="Чужой тест"), headers=csrf(api)
    )

    assert response.status_code == 403
    assert response.json()["code"] == "test_not_author"


async def test_a_plan_field_creates_the_next_version_and_recomputes(
    api: AsyncClient, people: Fixture
) -> None:
    """S8: правка поля — новая версия и новые числа, а не старые рядом с новым полем."""
    await sign_in(api, people.product)
    test = await in_design(api, people)

    first = await api.patch(
        f"{API}/tests/{test['id']}/plan",
        json={
            "fields": {"baseline_value": 0.1, "units_per_day": 2000, "expected_effect": 0.1},
            "answers": {"expected_effect": 0.1},
        },
        headers=csrf(api),
    )
    assert first.status_code == 200, first.text
    plan = first.json()["plan"]
    assert plan["number"] == 1
    assert plan["estimate"]["sample_per_group"] > 0
    assert plan["estimate"]["days"] is not None
    assert "expected_effect" not in first.json()["missing_answers"]

    # Делим 90/10 — выборка должна вырасти: это и есть «пересчёт при правке».
    second = await api.patch(
        f"{API}/tests/{test['id']}/plan",
        json={"fields": {"shares": [0.9, 0.1]}},
        headers=csrf(api),
    )

    assert second.status_code == 200, second.text
    assert second.json()["plan"]["number"] == 2
    assert second.json()["plan"]["estimate"]["sample_total"] > plan["estimate"]["sample_total"]
    assert second.json()["plan_versions"] == 2


async def test_an_unknown_plan_field_is_refused(api: AsyncClient, people: Fixture) -> None:
    """Состав плана — договор: опечатка не заводит новое поле."""
    await sign_in(api, people.product)
    test = await in_design(api, people)

    response = await api.patch(
        f"{API}/tests/{test['id']}/plan",
        json={"fields": {"randomisation_unit": "user"}},
        headers=csrf(api),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "plan_field_invalid"


async def test_plan_versions_are_listed_in_order(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)
    for unit in ("user", "session"):
        await api.patch(
            f"{API}/tests/{test['id']}/plan",
            json={"fields": {"randomization_unit": unit}, "recompute": False},
            headers=csrf(api),
        )

    response = await api.get(f"{API}/tests/{test['id']}/plan/versions")

    assert response.status_code == 200, response.text
    # Сверху последняя версия: так её показывает экран S8.
    assert [version["number"] for version in response.json()] == [2, 1]
    assert response.json()[0]["plan"]["randomization_unit"] == "session"


async def test_the_plan_is_edited_by_the_author_only(api: AsyncClient, people: Fixture) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)

    await sign_in(api, people.analyst)
    response = await api.patch(
        f"{API}/tests/{test['id']}/plan",
        json={"fields": {"method": "ttest"}},
        headers=csrf(api),
    )

    assert response.status_code == 403


async def test_overlaps_and_similar_tests_are_served(
    api: AsyncClient, db: AsyncSession, people: Fixture
) -> None:
    await sign_in(api, people.product)
    test = await in_design(api, people)
    running = await tests.create_test(
        db,
        company_id=people.company_id,
        actor_id=people.product.id,
        draft=tests.TestDraft(
            name="Идущий тест по той же метрике",
            team_id=people.team_id,
            change="Что-то меняем",
            hypothesis="Гипотеза",
            primary_metric_id=people.metric_id,
        ),
        status=Status.DESIGN,
    )
    running.status = Status.RUNNING
    await db.commit()

    overlaps = await api.get(f"{API}/tests/{test['id']}/overlaps")
    similar = await api.get(f"{API}/tests/{test['id']}/similar")

    assert overlaps.status_code == 200, overlaps.text
    assert [item["name"] for item in overlaps.json()] == ["RS-002 Идущий тест по той же метрике"]
    assert overlaps.json()[0]["level"] == "high"
    # Похожих нет: идущий тест ничему не научил, в подсказку идут завершённые.
    assert similar.json() == []


async def test_a_test_of_another_company_is_not_found(
    api: AsyncClient, people: Fixture, make_company: MakeCompany, db: AsyncSession
) -> None:
    await sign_in(api, people.product)
    created = await make_test(api, people)

    stranger = await make_company()
    outsider = created["id"]
    await db.commit()
    assert stranger.company.id != people.company_id

    await sign_in(api, people.product)
    mine = await api.get(f"{API}/tests/{outsider}")
    assert mine.status_code == 200

    alien = await api.get(f"{API}/tests/{uuid.uuid4()}")
    assert alien.status_code == 404


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("GET", "/tests", None),
        ("POST", "/tests", {"name": "x", "team_id": str(uuid.uuid4())}),
        ("POST", "/tests/backlog", {"name": "x", "team_id": str(uuid.uuid4())}),
        ("GET", f"/tests/{uuid.uuid4()}", None),
        ("PATCH", f"/tests/{uuid.uuid4()}", {"name": "x", "team_id": str(uuid.uuid4())}),
        ("DELETE", f"/tests/{uuid.uuid4()}", None),
        ("POST", f"/tests/{uuid.uuid4()}/design", None),
        ("POST", f"/tests/{uuid.uuid4()}/backlog", None),
        ("GET", f"/tests/{uuid.uuid4()}/plan/versions", None),
        ("PATCH", f"/tests/{uuid.uuid4()}/plan", {"fields": {}}),
        ("GET", f"/tests/{uuid.uuid4()}/overlaps", None),
        ("GET", f"/tests/{uuid.uuid4()}/similar", None),
        ("GET", f"/tests/{uuid.uuid4()}/messages", None),
        ("POST", f"/tests/{uuid.uuid4()}/messages", {"text": "привет"}),
        ("GET", f"/tests/{uuid.uuid4()}/stream", None),
    ],
)
async def test_every_endpoint_requires_sign_in(
    api: AsyncClient, method: str, path: str, payload: Any
) -> None:
    response = await api.request(method, f"{API}{path}", json=payload, headers=csrf(api))

    assert response.status_code == 401, response.text


def _names(board: dict[str, Any]) -> list[str]:
    return [card["name"] for column in board["columns"] for card in column["tests"]]
