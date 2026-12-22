"""API проверки дизайна (этап 5, шаг 5): права ролей, изоляция, путь целиком."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeCompany, MakeUser, csrf
from tests.stage_3.conftest import demo_connection
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_baseline import SQL
from tests.stage_5.test_review import Scene, add_sql, add_test
from verdict.config import Settings
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft
from verdict.modules.org import service as org
from verdict.modules.org.models import Role, User
from verdict.modules.tests import review_router, tasks
from verdict.modules.warehouse import service as warehouse
from verdict.worker import use_sessions

pytestmark = pytest.mark.stage_5

API = "/api/v1"
NOBODY = str(uuid.uuid4())
REVIEWERS = frozenset({Role.OWNER, Role.ANALYST})
EVERYONE = frozenset(Role)

# Каждый эндпоинт роутера: метод, путь, тело, роли. Полноту таблицы проверяет тест.
ENDPOINTS: list[tuple[str, str, Any, frozenset[Role]]] = [
    ("POST", "/submit", {}, EVERYONE),
    ("POST", "/withdraw", None, EVERYONE),
    ("GET", "/review", None, EVERYONE),
    ("POST", "/review/take", None, REVIEWERS),
    ("PATCH", "/review/plan", {"version_id": NOBODY}, REVIEWERS),
    ("POST", "/review/approve", {"version_id": NOBODY}, REVIEWERS),
    ("POST", "/review/return", {"version_id": NOBODY, "comment": "x"}, REVIEWERS),
    ("GET", "/plan/changes?number=1", None, EVERYONE),
    ("POST", "/baseline", {"sql": "select 1"}, REVIEWERS),
    ("GET", "/baseline", None, EVERYONE),
    ("GET", "/baseline/{run_id}", None, EVERYONE),
    ("POST", "/baseline/{run_id}/confirm", None, REVIEWERS),
    ("POST", "/baseline/{run_id}/refuse", None, REVIEWERS),
    ("POST", "/baseline/{run_id}/apply", {"version_id": NOBODY}, REVIEWERS),
    ("POST", "/baseline/{run_id}/save", {"title": "x"}, REVIEWERS),
    # Проверку назначений запускает автор на дизайне или взявший проверку (этап 7).
    ("POST", "/assignment-checks", None, EVERYONE),
    ("GET", "/assignment-checks", None, EVERYONE),
    ("GET", "/assignment-checks/{run_id}", None, EVERYONE),
    ("POST", "/assignment-checks/{run_id}/confirm", None, REVIEWERS),
    ("POST", "/assignment-checks/{run_id}/refuse", None, REVIEWERS),
]
IDS = [f"{method} {path}" for method, path, _, _ in ENDPOINTS]
CASES = [(method, path, body) for method, path, body, _ in ENDPOINTS]


@dataclass
class Crew:
    """Команда с автором и двумя одобряющими, плюс посторонние."""

    scene: Scene
    owner: User
    product: User
    first: User
    second: User
    # Аналитик той же компании из другой команды.
    other_team: User
    # Владелец другой компании: у себя ему можно всё.
    stranger: User

    @property
    def url(self) -> str:
        return f"{API}/tests/{self.scene.test_id}"


@pytest.fixture
async def crew(db: AsyncSession, make_company: MakeCompany, make_user: MakeUser) -> Crew:
    company_id = (await make_company()).company.id
    foreign_id = (await make_company()).company.id
    owner = await make_user(company_id=company_id, role=Role.OWNER)
    product = await make_user(company_id=company_id, role=Role.PRODUCT)
    first = await make_user(company_id=company_id, role=Role.ANALYST)
    second = await make_user(company_id=company_id, role=Role.ANALYST)
    other_team = await make_user(company_id=company_id, role=Role.ANALYST)
    stranger = await make_user(company_id=foreign_id, role=Role.OWNER)
    await db.commit()
    team = await org.create_team(
        db,
        company_id=company_id,
        name="Рост",
        description="",
        approver_ids=[first.id, second.id],
        actor_id=owner.id,
    )
    await org.set_team_members(
        db,
        company_id=company_id,
        team_id=team.id,
        user_ids=[product.id, first.id, second.id],
        actor_id=owner.id,
    )
    metric = await catalog.create_metric(
        db,
        company_id=company_id,
        actor_id=first.id,
        draft=MetricDraft(
            name="Конверсия",
            unit=MetricUnit.USER,
            metric_type=MetricType.PROPORTION,
            direction=MetricDirection.UP,
            definition="Доля с заказом",
        ),
    )
    scene = Scene(
        company_id=company_id,
        owner_id=owner.id,
        product_id=product.id,
        first_id=first.id,
        second_id=second.id,
        team_id=team.id,
        metric_id=metric.id,
        test_id=uuid.uuid4(),
    )
    scene.test_id = await add_test(db, scene, product.id)
    await db.commit()
    return Crew(scene, owner, product, first, second, other_team, stranger)


async def call(api: AsyncClient, crew: Crew, method: str, path: str, body: Any = None) -> Response:
    url = crew.url + path.replace("{run_id}", NOBODY)
    return await api.request(method, url, json=body, headers=csrf(api))


async def ok(api: AsyncClient, crew: Crew, method: str, path: str, body: Any = None) -> Any:
    response = await call(api, crew, method, path, body)
    assert response.is_success, response.text
    return response.json()


async def refused(
    api: AsyncClient, crew: Crew, method: str, path: str, body: Any = None
) -> tuple[int, str]:
    response = await call(api, crew, method, path, body)
    return response.status_code, response.json()["code"]


async def version_id(api: AsyncClient, crew: Crew) -> str:
    response = await api.get(crew.url)
    assert response.status_code == 200, response.text
    found: str = response.json()["plan"]["id"]
    return found


async def taken(api: AsyncClient, crew: Crew) -> None:
    """Отправлено автором, взято первым аналитиком; вошёл он же."""
    await sign_in(api, crew.product)
    await ok(api, crew, "POST", "/submit", {})
    await sign_in(api, crew.first)
    await ok(api, crew, "POST", "/review/take")


async def queued(db: AsyncSession, task: str) -> int:
    count = await db.scalar(
        text("SELECT count(*) FROM procrastinate_jobs WHERE task_name = :task"), {"task": task}
    )
    return int(count or 0)


async def work(sessions: async_sessionmaker[AsyncSession], run_id: str) -> None:
    """Задача воркера: в тесте выполняем её руками."""
    use_sessions(sessions)
    try:
        await tasks.run_baseline(query_run_id=run_id)
    finally:
        use_sessions(None)


# --- права и изоляция ---------------------------------------------------------------------


def test_the_table_covers_every_endpoint() -> None:
    declared = {
        (method, route.path.removeprefix("/tests/{test_id}"))
        for route in review_router.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    }
    assert {(method, path.split("?")[0]) for method, path, _ in CASES} == declared


@pytest.mark.parametrize(("method", "path", "body"), CASES, ids=IDS)
async def test_sign_in_is_required(
    api: AsyncClient, crew: Crew, method: str, path: str, body: Any
) -> None:
    response = await call(api, crew, method, path, body)
    assert response.status_code == 401, response.text


async def test_another_company_and_another_team_see_nothing(api: AsyncClient, crew: Crew) -> None:
    for user in (crew.stranger, crew.other_team):
        await sign_in(api, user)
        for method, path, body in CASES:
            response = await call(api, crew, method, path, body)
            assert response.status_code == 404, f"{user.role} {method} {path}: {response.text}"


@pytest.mark.parametrize("role", list(Role))
async def test_roles_follow_section_16(api: AsyncClient, crew: Crew, role: Role) -> None:
    """Роль отсекает `forbidden`; отношение к тесту отказывает своим кодом."""
    user = {Role.OWNER: crew.owner, Role.ANALYST: crew.first, Role.PRODUCT: crew.product}[role]
    await sign_in(api, user)
    for method, path, body, allowed in ENDPOINTS:
        response = await call(api, crew, method, path, body)
        by_role = response.status_code == 403 and response.json()["code"] == "forbidden"
        assert by_role == (role not in allowed), f"{method} {path}: {response.text}"


async def test_the_rest_of_the_test_is_closed_to_another_team_too(
    api: AsyncClient, crew: Crew
) -> None:
    """Раздел 16: «Смотреть тесты — свои команды». На этапе 4 этого не было."""
    await sign_in(api, crew.other_team)
    for path in ("", "/plan/versions", "/overlaps", "/similar", "/messages", "/stream"):
        response = await api.get(crew.url + path)
        assert response.status_code == 404, f"{path}: {response.text}"


async def test_the_team_filter_does_not_open_another_team(api: AsyncClient, crew: Crew) -> None:
    async def cards(user: User) -> int:
        await sign_in(api, user)
        board = await api.get(f"{API}/tests", params={"team_id": str(crew.scene.team_id)})
        return sum(column["count"] for column in board.json()["columns"])

    assert await cards(crew.owner) == 1
    assert await cards(crew.first) == 1
    assert await cards(crew.other_team) == 0


async def test_the_author_keeps_the_test_after_leaving_the_team(
    api: AsyncClient, db: AsyncSession, crew: Crew
) -> None:
    await org.set_team_members(
        db,
        company_id=crew.scene.company_id,
        team_id=crew.scene.team_id,
        user_ids=[crew.first.id, crew.second.id],
        actor_id=crew.owner.id,
    )
    await db.commit()
    await sign_in(api, crew.product)
    assert (await api.get(crew.url)).status_code == 200


# --- путь ---------------------------------------------------------------------------------


async def test_from_submit_to_approval(api: AsyncClient, db: AsyncSession, crew: Crew) -> None:
    await add_sql(db, crew.scene, "select 1 as unit_id, 1 as value", verified=True)
    await sign_in(api, crew.product)
    before = await ok(api, crew, "GET", "/review")
    load = {item["user_id"]: item["open_reviews"] for item in before["reviewers"]}
    assert load == {str(crew.first.id): 0, str(crew.second.id): 0}
    assert before["fixed_reviewer_id"] is None

    letters = await queued(db, "notify.send")
    sent = await ok(api, crew, "POST", "/submit", {"comment": "Посмотрите эффект"})
    assert (sent["status"], sent["review_taken_at"]) == ("design_review", None)
    # Письма обоим аналитикам ушли в очередь вместе с действием.
    assert await queued(db, "notify.send") == letters + 2

    await sign_in(api, crew.first)
    waiting = await ok(api, crew, "GET", "/review")
    assert (waiting["can_take"], waiting["can_decide"]) == (True, False)
    assert waiting["comment"] == "Посмотрите эффект"
    await ok(api, crew, "POST", "/review/take")

    await sign_in(api, crew.second)
    held = await ok(api, crew, "GET", "/review")
    assert (held["can_take"], held["can_decide"]) == (False, False)
    assert await refused(api, crew, "POST", "/review/take") == (409, "review_taken")

    await sign_in(api, crew.first)
    mine = await ok(api, crew, "GET", "/review")
    assert (mine["can_take"], mine["can_decide"]) == (False, True)
    load = {item["user_id"]: item["open_reviews"] for item in mine["reviewers"]}
    assert load == {str(crew.first.id): 1, str(crew.second.id): 0}
    edit = {
        "version_id": await version_id(api, crew),
        "fields": {"baseline_value": 0.1, "units_per_day": 4000},
        "answers": {"expected_effect": 0.1},
    }
    edited = await ok(api, crew, "PATCH", "/review/plan", edit)
    number = edited["test"]["plan"]["number"]
    assert {"baseline_value", "expected_effect"} <= {item["field"] for item in edited["changes"]}
    assert await ok(api, crew, "GET", f"/plan/changes?number={number}") == edited["changes"]

    last = {"version_id": await version_id(api, crew)}
    signed = await ok(api, crew, "POST", "/review/approve", last)
    assert (signed["decision"], signed["reviewer_id"]) == ("approved", str(crew.first.id))
    done = (await api.get(crew.url)).json()
    assert done["status"] == "approved"
    assert done["plan"]["frozen_at"] is not None


async def test_a_returned_test_goes_back_to_the_same_analyst(api: AsyncClient, crew: Crew) -> None:
    await taken(api, crew)
    body: dict[str, Any] = {"version_id": await version_id(api, crew)}
    silent = await refused(api, crew, "POST", "/review/return", body)
    assert silent == (409, "return_comment_required")
    body |= {"comment": "Эффект завышен", "field_refs": ["expected_effect"]}
    await ok(api, crew, "POST", "/review/return", body)

    await sign_in(api, crew.product)
    state = await ok(api, crew, "GET", "/review")
    assert state["fixed_reviewer_id"] == str(crew.first.id)
    assert state["approvals"][0]["field_refs"] == ["expected_effect"]
    other = await refused(api, crew, "POST", "/submit", {"reviewer_id": str(crew.second.id)})
    assert other == (409, "reviewer_is_fixed")


async def test_withdraw_works_until_somebody_takes_the_test(api: AsyncClient, crew: Crew) -> None:
    await sign_in(api, crew.product)
    await ok(api, crew, "POST", "/submit", {})
    assert (await ok(api, crew, "POST", "/withdraw"))["status"] == "design"
    await taken(api, crew)
    await sign_in(api, crew.product)
    assert await refused(api, crew, "POST", "/withdraw") == (409, "review_taken")


async def test_a_stale_version_is_not_signed(api: AsyncClient, crew: Crew) -> None:
    await taken(api, crew)
    seen = {"version_id": await version_id(api, crew)}
    await ok(api, crew, "PATCH", "/review/plan", {**seen, "fields": {"method": "z-тест"}})
    late = await refused(api, crew, "POST", "/review/approve", seen)
    assert late == (409, "plan_version_stale")


# --- SQL базовых значений -----------------------------------------------------------------


async def test_baseline_from_sql_to_plan_and_library(
    api: AsyncClient,
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    crew: Crew,
) -> None:
    await demo_connection(db, settings, crew.scene.company_id)
    await taken(api, crew)
    # Очередь живёт вне транзакции теста, поэтому считаем прибавку.
    was = await queued(db, "tests.run_baseline")

    run = await ok(api, crew, "POST", "/baseline", {"sql": SQL})
    assert (run["status"], run["plan_fields"]) == ("estimated", None)
    assert await queued(db, "tests.run_baseline") == was + 1
    await work(sessions, run["id"])

    done = await ok(api, crew, "GET", f"/baseline/{run['id']}")
    assert done["status"] == "done"
    assert done["sql"] == SQL.strip()
    assert done["plan_fields"]["baseline_value"] == done["result_aggregates"]["value"]
    assert [item["id"] for item in await ok(api, crew, "GET", "/baseline")] == [run["id"]]

    last = {"version_id": await version_id(api, crew)}
    applied = await ok(api, crew, "POST", f"/baseline/{run['id']}/apply", last)
    assert applied["test"]["plan"]["baseline_run_id"] == run["id"]
    assert "baseline_sql" in {item["group"] for item in applied["changes"]}

    saved = await ok(api, crew, "POST", f"/baseline/{run['id']}/save", {"title": "Доля оплат"})
    assert saved["status"] == "proposed"


async def test_expensive_baseline_is_confirmed_here_and_not_in_the_catalog(
    api: AsyncClient, db: AsyncSession, settings: Settings, crew: Crew
) -> None:
    await demo_connection(db, settings, crew.scene.company_id)
    limits = await warehouse.limits(db, crew.scene.company_id)
    limits.max_scanned_rows = 1
    db.add(limits)
    await db.commit()
    await taken(api, crew)
    # Очередь живёт вне транзакции теста, поэтому считаем прибавку.
    was = await queued(db, "tests.run_baseline")

    run = await ok(api, crew, "POST", "/baseline", {"sql": SQL})
    assert (run["status"], run["over_limit"]) == ("needs_confirmation", True)
    assert await queued(db, "tests.run_baseline") == was

    for decision in ("confirm", "refuse"):
        wrong = await api.post(f"{API}/catalog/checks/{run['id']}/{decision}", headers=csrf(api))
        assert wrong.status_code == 404, wrong.text

    # Платит компания: согласиться может и владелец, который тест не проверяет.
    await sign_in(api, crew.owner)
    confirmed = await ok(api, crew, "POST", f"/baseline/{run['id']}/confirm")
    assert confirmed["status"] == "confirmed"
    assert await queued(db, "tests.run_baseline") == was + 1

    await sign_in(api, crew.first)
    second = await ok(api, crew, "POST", "/baseline", {"sql": SQL})
    rejected = await ok(api, crew, "POST", f"/baseline/{second['id']}/refuse")
    assert rejected["status"] == "refused"
    assert await queued(db, "tests.run_baseline") == was + 1


async def test_a_run_of_another_test_is_not_found(
    api: AsyncClient, db: AsyncSession, settings: Settings, crew: Crew
) -> None:
    await demo_connection(db, settings, crew.scene.company_id)
    await taken(api, crew)
    run = await ok(api, crew, "POST", "/baseline", {"sql": SQL})
    neighbour = await add_test(db, crew.scene, crew.product.id)
    await db.commit()
    response = await api.get(f"{API}/tests/{neighbour}/baseline/{run['id']}")
    assert response.status_code == 404


async def test_a_backward_period_is_refused(api: AsyncClient, crew: Crew) -> None:
    await taken(api, crew)
    body = {"sql": SQL, "start": "2026-12-10T00:00:00Z", "end": "2026-12-01T00:00:00Z"}
    assert await refused(api, crew, "POST", "/baseline", body) == (409, "baseline_bad_period")


# --- доска: «у кого сейчас» и «Ждут меня» (S6, N2) ------------------------------------------


async def waiting_for(api: AsyncClient, crew: Crew, user: User) -> list[str]:
    """Что видит человек под фильтром «Ждут меня»: у теста — от кого ждут хода."""
    await sign_in(api, user)
    response = await api.get(f"{API}/tests?waiting=true")
    assert response.status_code == 200, response.text
    cards = [card for column in response.json()["columns"] for card in column["tests"]]
    assert {card["id"] for card in cards} <= {str(crew.scene.test_id)}
    return [user_id for card in cards for user_id in card["waiting_on"]]


async def test_board_shows_whose_move_it_is(api: AsyncClient, crew: Crew) -> None:
    author, first, second = crew.product, crew.first, crew.second
    assert await waiting_for(api, crew, author) == [str(author.id)]
    assert await waiting_for(api, crew, first) == []

    # В пуле: ход за любым одобряющим, автор ждёт.
    await sign_in(api, author)
    await ok(api, crew, "POST", "/submit", {})
    pool = {str(first.id), str(second.id)}
    assert set(await waiting_for(api, crew, first)) == pool
    assert set(await waiting_for(api, crew, second)) == pool
    assert await waiting_for(api, crew, author) == []
    # Владелец видит тест, но не одобряет в этой команде.
    assert await waiting_for(api, crew, crew.owner) == []

    # Взят: только за взявшим.
    await sign_in(api, first)
    await ok(api, crew, "POST", "/review/take")
    assert await waiting_for(api, crew, first) == [str(first.id)]
    assert await waiting_for(api, crew, second) == []

    # Возвращён: снова за автором, хотя аналитик остаётся на карточке.
    await sign_in(api, first)
    version = await version_id(api, crew)
    await ok(api, crew, "POST", "/review/return", {"version_id": version, "comment": "Эффект"})
    assert await waiting_for(api, crew, author) == [str(author.id)]
    assert await waiting_for(api, crew, first) == []


async def test_review_of_a_former_approver_waits_for_the_others(
    api: AsyncClient, crew: Crew, db: AsyncSession
) -> None:
    await taken(api, crew)
    await org.set_team_members(
        db,
        company_id=crew.scene.company_id,
        team_id=crew.scene.team_id,
        user_ids=[crew.product.id, crew.second.id],
        actor_id=crew.owner.id,
    )
    await db.commit()
    assert await waiting_for(api, crew, crew.second) == [str(crew.second.id)]


async def test_backlog_waits_for_nobody(api: AsyncClient, crew: Crew) -> None:
    await sign_in(api, crew.product)
    moved = await api.post(f"{crew.url}/backlog", headers=csrf(api))
    assert moved.status_code == 200, moved.text
    assert await waiting_for(api, crew, crew.product) == []
