"""Канбан S6 целиком (этап 9, шаг 2): красная карточка и что двигают руками.

Красная — когда ход за кем-то дольше двух рабочих дней в поясе компании (тот
же срок, что у напоминания 15.4). Идея, идущий тест и решение никого не ждут и
не краснеют. Руками двигается только своя идея из бэклога в дизайн — и только
с полной формой (S7).
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient

from tests.conftest import csrf
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import API, Crew
from verdict.modules.tests import service
from verdict.modules.tests.models import Test as TestRow
from verdict.modules.tests.models import Turn

pytestmark = pytest.mark.stage_9

MOSCOW = ZoneInfo("Europe/Moscow")
# Пятница, 18 декабря 2026, полдень по Москве.
FRIDAY = datetime(2026, 12, 18, 9, tzinfo=UTC)


def _since(moment: datetime) -> TestRow:
    return TestRow(status_changed_at=moment)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # Выходные не считаются: в понедельник прошёл один рабочий день.
        (datetime(2026, 12, 21, 9, tzinfo=UTC), False),
        # Вторник, то же время — два рабочих дня, карточка красная.
        (datetime(2026, 12, 22, 9, tzinfo=UTC), True),
    ],
)
def test_overdue_counts_working_days(now: datetime, expected: bool) -> None:
    assert service.overdue(_since(FRIDAY), turn=Turn.POOL, zone=MOSCOW, now=now) is expected


def test_nobody_waits_so_nothing_turns_red() -> None:
    long_ago = datetime(2026, 1, 1, tzinfo=UTC)
    assert service.overdue(_since(long_ago), turn=Turn.NOBODY, zone=MOSCOW) is False


async def test_the_board_marks_overdue_cards(api: AsyncClient, crew: Crew) -> None:
    await sign_in(api, crew.product)
    board = (await api.get(f"{API}/tests")).json()
    [card] = [card for column in board["columns"] for card in column["tests"]]
    # Только что созданный тест в дизайне: ход за автором, ждать ещё нечего.
    assert card["turn"] == "author"
    assert card["overdue"] is False


async def test_only_the_author_moves_an_idea_into_design(api: AsyncClient, crew: Crew) -> None:
    await sign_in(api, crew.product)
    idea = await api.post(
        f"{API}/tests/backlog",
        json={"name": "Идея про онбординг", "team_id": str(crew.scene.team_id)},
        headers=csrf(api),
    )
    assert idea.status_code == 201, idea.text
    idea_id = idea.json()["id"]

    # Без полной формы — отказ, по которому экран откроет форму.
    response = await api.post(f"{API}/tests/{idea_id}/design", headers=csrf(api))
    assert response.status_code == 409
    assert response.json()["code"] == "test_form_incomplete"

    await sign_in(api, crew.first)
    response = await api.post(f"{API}/tests/{idea_id}/design", headers=csrf(api))
    assert response.status_code == 403
