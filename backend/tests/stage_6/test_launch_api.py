"""API запуска, изменения плана и остановки (этап 6, шаг 2): права, изоляция, путь."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeUser, csrf
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review import add_sql, approve, submit, take
from tests.stage_5.test_review_api import NOBODY, REVIEWERS, Crew, call, ok, refused, version_id
from verdict.modules.org import service as org
from verdict.modules.org.models import Role, User
from verdict.modules.tests import launch_router
from verdict.modules.tests import service as tests

pytestmark = pytest.mark.stage_6

API = "/api/v1"
EVERYONE = frozenset(Role)
CHANGE = f"/plan-changes/{NOBODY}"

# Каждый эндпоинт роутера: метод, путь, тело, роли. Полноту таблицы проверяет тест.
ENDPOINTS: list[tuple[str, str, Any, frozenset[Role]]] = [
    ("GET", "/run", None, EVERYONE),
    ("POST", "/launch", {"started_on": "2026-01-01"}, EVERYONE),
    ("PUT", "/launch/planned-start", {"planned_start": "2026-01-01"}, EVERYONE),
    ("POST", "/plan-changes/preview", {"version_id": NOBODY}, EVERYONE),
    ("POST", "/plan-changes", {"version_id": NOBODY}, EVERYONE),
    ("POST", f"{CHANGE}/approve", {}, REVIEWERS),
    ("POST", f"{CHANGE}/return", {}, REVIEWERS),
    ("POST", f"{CHANGE}/withdraw", None, EVERYONE),
    ("POST", "/stop", {"reason": "harm"}, EVERYONE),
]
IDS = [f"{method} {path.replace(NOBODY, 'id')}" for method, path, _, _ in ENDPOINTS]


def today() -> date:
    return datetime.now(ZoneInfo("Europe/Moscow")).date()


def day(shift: int) -> str:
    return (today() + timedelta(days=shift)).isoformat()


@pytest.fixture
async def approved(db: AsyncSession, crew: Crew) -> Crew:
    """Одобренный тест со сроком 14 дней."""
    scene = crew.scene
    version = await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={"baseline_value": 0.1, "units_per_day": 8300},
    )
    await tests.recompute(db, version=version)
    await add_sql(db, scene, "select 1", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await approve(db, scene, scene.first_id)
    return crew


async def launched(api: AsyncClient, crew: Crew) -> Any:
    await sign_in(api, crew.product)
    return await ok(api, crew, "POST", "/launch", {"started_on": day(0)})


async def asked(api: AsyncClient, crew: Crew, days: int = 21) -> str:
    """Просьба продукта о новом сроке; возвращает её id."""
    body = {
        "version_id": await version_id(api, crew),
        "fields": {"duration_days": days},
        "reason": "Не набрали выборку",
    }
    await ok(api, crew, "POST", "/plan-changes", body)
    found: str = (await ok(api, crew, "GET", "/run"))["changes"][0]["id"]
    return found


async def card(api: AsyncClient, user: User) -> dict[str, Any]:
    await sign_in(api, user)
    board = (await api.get(f"{API}/tests")).json()
    cards = [item for column in board["columns"] for item in column["tests"]]
    assert len(cards) == 1
    found: dict[str, Any] = cards[0]
    return found


# --- права и изоляция ---------------------------------------------------------------------


def test_the_table_covers_every_endpoint() -> None:
    declared = {
        (method, route.path.removeprefix("/tests/{test_id}"))
        for route in launch_router.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    }
    listed = {(method, path.replace(NOBODY, "{change_id}")) for method, path, _, _ in ENDPOINTS}
    assert listed == declared


@pytest.mark.parametrize(("method", "path", "body", "allowed"), ENDPOINTS, ids=IDS)
async def test_sign_in_is_required(
    api: AsyncClient, crew: Crew, method: str, path: str, body: Any, allowed: frozenset[Role]
) -> None:
    assert (await call(api, crew, method, path, body)).status_code == 401


async def test_another_company_and_another_team_see_nothing(
    api: AsyncClient, approved: Crew
) -> None:
    for user in (approved.stranger, approved.other_team):
        await sign_in(api, user)
        for method, path, body, _ in ENDPOINTS:
            response = await call(api, approved, method, path, body)
            assert response.status_code == 404, f"{user.role} {method} {path}: {response.text}"


@pytest.mark.parametrize("role", list(Role))
async def test_roles_follow_section_16(api: AsyncClient, approved: Crew, role: Role) -> None:
    users = {
        Role.OWNER: approved.owner,
        Role.ANALYST: approved.first,
        Role.PRODUCT: approved.product,
    }
    await sign_in(api, users[role])
    for method, path, body, allowed in ENDPOINTS:
        response = await call(api, approved, method, path, body)
        by_role = response.status_code == 403 and response.json()["code"] == "forbidden"
        assert by_role == (role not in allowed), f"{method} {path}: {response.text}"


async def test_a_product_of_the_team_only_looks_at_anothers_test(
    api: AsyncClient, db: AsyncSession, make_user: MakeUser, approved: Crew
) -> None:
    scene = approved.scene
    mate = await make_user(company_id=scene.company_id, role=Role.PRODUCT)
    await db.commit()
    await org.set_team_members(
        db,
        company_id=scene.company_id,
        team_id=scene.team_id,
        user_ids=[approved.product.id, approved.first.id, approved.second.id, mate.id],
        actor_id=approved.owner.id,
    )
    await db.commit()
    await sign_in(api, mate)

    assert (await ok(api, approved, "GET", "/run"))["can_manage"] is False
    version = await version_id(api, approved)
    edit = {"version_id": version, "fields": {"duration_days": 21}, "reason": "x"}
    for method, path, body in (
        ("POST", "/launch", {"started_on": day(0)}),
        ("PUT", "/launch/planned-start", {"planned_start": day(3), "reason": "x"}),
        ("POST", "/plan-changes/preview", edit),
        ("POST", "/plan-changes", edit),
        ("POST", "/stop", {"reason": "harm", "details": "x"}),
    ):
        answer = await refused(api, approved, method, path, body)
        assert answer == (403, "launch_not_allowed"), path


# --- путь ---------------------------------------------------------------------------------


async def test_from_launch_to_a_longer_plan(api: AsyncClient, approved: Crew) -> None:
    started = await launched(api, approved)
    assert started["status"] == "running"
    first = started["plan"]["id"]
    run = await ok(api, approved, "GET", "/run")
    assert (run["started_on"], run["planned_stop"]) == (day(0), day(14))
    assert (run["today"], run["duration_days"], run["timezone"]) == (day(0), 14, "Europe/Moscow")
    assert (run["can_manage"], run["can_decide"]) == (True, False)

    edit = {"version_id": first, "fields": {"duration_days": 21}}
    preview = await ok(api, approved, "POST", "/plan-changes/preview", edit)
    assert (preview["planned_stop"], preview["needs_approval"]) == (day(21), True)
    assert {"duration_days", "duration_mde_relative"} <= {item["field"] for item in preview["diff"]}
    # Просмотр ничего не оставил.
    assert (await ok(api, approved, "GET", "/run"))["changes"] == []
    assert (await api.get(approved.url)).json()["plan_versions"] == started["plan_versions"]

    change_id = await asked(api, approved)
    waiting = await ok(api, approved, "GET", "/run")
    assert waiting["can_withdraw"] is True
    assert waiting["planned_stop"] == day(14)
    asked_for = waiting["changes"][0]
    assert (asked_for["status"], asked_for["planned_stop"]) == ("pending", day(21))
    assert asked_for["diff"] == preview["diff"]
    # Экран показывает действующий план, а не предложенный.
    assert (await api.get(approved.url)).json()["plan"]["id"] == first

    await sign_in(api, approved.second)
    assert (await ok(api, approved, "GET", "/run"))["can_decide"] is True
    path = f"/plan-changes/{change_id}"
    silent = await refused(api, approved, "POST", f"{path}/return", {})
    assert silent == (409, "return_comment_required")
    done = await ok(api, approved, "POST", f"{path}/approve", {})
    assert (done["status"], done["plan"]["id"]) == ("running", asked_for["version_id"])
    after = await ok(api, approved, "GET", "/run")
    assert (after["planned_stop"], after["duration_days"]) == (day(21), 21)
    assert (after["can_decide"], after["changes"][0]["status"]) == (False, "approved")
    again = await refused(api, approved, "POST", f"{path}/approve", {})
    assert again == (409, "plan_change_not_pending")


async def test_an_approver_needs_no_second_signature(api: AsyncClient, approved: Crew) -> None:
    await launched(api, approved)
    await sign_in(api, approved.first)
    edit = {"version_id": await version_id(api, approved), "fields": {"duration_days": 21}}
    preview = await ok(api, approved, "POST", "/plan-changes/preview", edit)
    assert preview["needs_approval"] is False
    await ok(api, approved, "POST", "/plan-changes", {**edit, "reason": "Мало данных"})
    assert (await ok(api, approved, "GET", "/run"))["planned_stop"] == day(21)


async def test_withdraw_and_move_the_launch(api: AsyncClient, approved: Crew) -> None:
    await sign_in(api, approved.product)
    change_id = await asked(api, approved)
    body = {"started_on": day(0)}
    assert await refused(api, approved, "POST", "/launch", body) == (409, "plan_change_pending")
    await ok(api, approved, "POST", f"/plan-changes/{change_id}/withdraw")

    moved = {"planned_start": day(3), "reason": "Релиз переехал"}
    answer = await ok(api, approved, "PUT", "/launch/planned-start", moved)
    assert (answer["planned_start"], answer["status"]) == (day(3), "approved")


async def test_early_stop_needs_a_known_reason_and_details(
    api: AsyncClient, approved: Crew
) -> None:
    await launched(api, approved)
    unknown = await call(api, approved, "POST", "/stop", {"reason": "bored", "details": "x"})
    assert unknown.status_code == 422
    silent = await refused(api, approved, "POST", "/stop", {"reason": "harm"})
    assert silent == (409, "stop_details_required")
    stopped = await ok(api, approved, "POST", "/stop", {"reason": "harm", "details": "Сбой"})
    assert stopped["status"] == "stopped_early"
    run = await ok(api, approved, "GET", "/run")
    assert (run["stop_reason"], run["stop_details"], run["can_manage"]) == ("harm", "Сбой", False)


async def test_an_overdue_decision_is_visible(
    api: AsyncClient, approved: Crew, monkeypatch: pytest.MonkeyPatch
) -> None:
    await launched(api, approved)
    await asked(api, approved)
    assert (await ok(api, approved, "GET", "/run"))["decision_overdue"] is False
    later = datetime.now(UTC) + timedelta(days=15)
    monkeypatch.setattr(launch_router, "_now", lambda: later)
    assert (await ok(api, approved, "GET", "/run"))["decision_overdue"] is True


# --- доска (S6) ---------------------------------------------------------------------------


async def test_the_board_shows_whose_move_it_is(api: AsyncClient, approved: Crew) -> None:
    author = [str(approved.product.id)]
    pool = {str(approved.first.id), str(approved.second.id)}
    ready = await card(api, approved.product)
    assert (ready["column"], ready["waiting_on"]) == ("development", author)

    await launched(api, approved)
    running = await card(api, approved.product)
    assert (running["column"], running["waiting_on"]) == ("running", [])
    assert (running["planned_stop"], running["change_pending"]) == (day(14), False)

    await asked(api, approved)
    asking = await card(api, approved.product)
    assert asking["change_pending"] is True
    # Решить может любой одобряющий, не только тот, кто проверял дизайн.
    assert set(asking["waiting_on"]) == pool

    await ok(api, approved, "POST", "/stop", {"reason": "harm", "details": "Сбой"})
    stopped = await card(api, approved.product)
    assert (stopped["column"], stopped["waiting_on"]) == ("analysis", [str(approved.first.id)])


# --- пояс компании ------------------------------------------------------------------------


async def test_the_company_timezone_moves_today_but_not_the_dates(
    api: AsyncClient, approved: Crew
) -> None:
    await launched(api, approved)
    await sign_in(api, approved.owner)
    url = f"{API}/company/timezone"
    wrong = await api.put(url, json={"timezone": "Europe/Atlantis"}, headers=csrf(api))
    assert wrong.status_code == 422

    zone = "Pacific/Pago_Pago"
    saved = await api.put(url, json={"timezone": zone}, headers=csrf(api))
    assert saved.json()["timezone"] == zone
    run = await ok(api, approved, "GET", "/run")
    assert run["today"] == datetime.now(ZoneInfo(zone)).date().isoformat()
    # Запуск остаётся в тот день, который назвал человек, и продление считается от него.
    assert (run["started_on"], run["planned_stop"]) == (day(0), day(14))
    edit = {"version_id": await version_id(api, approved), "fields": {"duration_days": 21}}
    preview = await ok(api, approved, "POST", "/plan-changes/preview", edit)
    assert preview["planned_stop"] == day(21)
