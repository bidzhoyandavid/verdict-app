"""Кто действует (раздел 5; этап 9, шаг 1): «у кого сейчас» и «Ждут меня» (N1, N2).

Контрольный набор ТЗ 17.11: у каждого статуса раздела 5 есть колонка и чей
ход; таблица проверяется целиком; «Ждут меня» показывает ровно то, что требует
действия, — по всему пути от анализа до решения; аналитик чужой команды тестов
не видит, владелец видит все.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import API, Crew
from tests.stage_7.conftest import longer
from tests.stage_7.test_analysis_run import _answer, _launch, _start, _work
from verdict.config import Settings
from verdict.modules.analysis import conclusion, service
from verdict.modules.analysis.models import AnalysisRun, AnalysisStatus
from verdict.modules.org.models import User
from verdict.modules.tests.models import COLUMN_OF, TURN_OF, BoardColumn, Turn
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_9

S, C, T = Status, BoardColumn, Turn

# Раздел 5 ТЗ: статус → колонка канбана → кто действует. Меняется вместе с ТЗ.
SECTION_5 = {
    S.BACKLOG: (C.BACKLOG, T.NOBODY),
    S.DESIGN: (C.DESIGN, T.AUTHOR),
    S.DESIGN_RETURNED: (C.DESIGN, T.AUTHOR),
    S.DESIGN_REVIEW: (C.DESIGN_REVIEW, T.POOL),
    S.APPROVED: (C.DEVELOPMENT, T.AUTHOR),
    S.RUNNING: (C.RUNNING, T.NOBODY),
    S.STOPPED_EARLY: (C.ANALYSIS, T.POOL),
    S.ANALYSIS_DUE: (C.ANALYSIS, T.AUTHOR_AND_SIGNERS),
    S.ANALYSIS: (C.ANALYSIS, T.AUTHOR_AND_SIGNERS),
    S.CONCLUSION_REVIEW: (C.ANALYSIS, T.SIGNERS),
    S.CONCLUSION_RETURNED: (C.ANALYSIS, T.AUTHOR_AND_SIGNERS),
    S.CONCLUDED: (C.ANALYSIS, T.AUTHOR),
    S.DECIDED: (C.DECISION, T.NOBODY),
}


def test_every_status_has_a_column_and_a_turn() -> None:
    assert set(SECTION_5) == set(Status)
    assert {status: (COLUMN_OF[status], TURN_OF[status]) for status in Status} == SECTION_5
    # Семь колонок S6 — и в каждой есть хоть один статус.
    assert set(COLUMN_OF.values()) == set(BoardColumn)


async def _card(api: AsyncClient, crew: Crew, user: User) -> dict[str, Any]:
    await sign_in(api, user)
    board: dict[str, Any] = (await api.get(f"{API}/tests")).json()
    found: list[dict[str, Any]] = [
        card
        for column in board["columns"]
        for card in column["tests"]
        if card["id"] == str(crew.scene.test_id)
    ]
    [card] = found
    return card


async def _waiting(api: AsyncClient, user: User) -> list[str]:
    await sign_in(api, user)
    board = (await api.get(f"{API}/tests", params={"waiting": "true"})).json()
    return [card["id"] for column in board["columns"] for card in column["tests"]]


async def _expect(
    api: AsyncClient, crew: Crew, turn: Turn, waiting: set[User], status: Status
) -> None:
    card = await _card(api, crew, crew.owner)
    assert card["status"] == status
    assert card["turn"] == turn
    assert set(card["waiting_on"]) == {str(user.id) for user in waiting}
    test_id = str(crew.scene.test_id)
    for user in (crew.product, crew.first, crew.second, crew.owner):
        shown = test_id in await _waiting(api, user)
        assert shown is (user in waiting), (status, user.role, shown)


async def _by_plan(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    """Анализ строго по плану: старт, запуск, расчёт, ответ «продолжить»."""
    run = await _start(db, crew, settings)
    run = await _work(db, await _launch(db, crew, run, crew.scene.product_id), settings)
    return await _answer(db, crew, run)


async def test_waiting_for_me_follows_the_test_from_analysis_to_decision(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    crew = analysable
    scene = crew.scene
    product, first = crew.product, crew.first

    # Остановлен досрочно: анализ за аналитиком — взявший проверку дизайна.
    await _expect(api, crew, Turn.POOL, {first}, Status.STOPPED_EARLY)

    # Анализ начат: вести его может и продакт, и подписавший план.
    run = await _start(db, crew, settings)
    await _expect(api, crew, Turn.AUTHOR_AND_SIGNERS, {product, first}, Status.ANALYSIS)

    # Отклонения ждут подписавшего план (15.5): ход только за ним.
    run.deviations = [{"type": "outliers", "upper_q": 0.99}]
    await db.commit()
    run = await _launch(db, crew, run, scene.product_id)
    assert run.status == AnalysisStatus.AWAITING_CONFIRMATION
    await _expect(api, crew, Turn.SIGNERS, {first}, Status.ANALYSIS)

    # Отменили — и посчитали заново без отклонений, до вывода на проверке.
    await service.cancel(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        run_id=run.id,
    )
    await db.commit()
    await longer(db, crew)
    run = await _by_plan(db, crew, settings)
    assert run.status == AnalysisStatus.DONE, run.error_detail
    await _expect(api, crew, Turn.SIGNERS, {first}, Status.CONCLUSION_REVIEW)

    await conclusion.send_back(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        run_id=run.id,
        comment="Почему выборка меньше плановой?",
    )
    await db.commit()
    await _expect(api, crew, Turn.AUTHOR_AND_SIGNERS, {product, first}, Status.CONCLUSION_RETURNED)

    run = await _by_plan(db, crew, settings)
    await conclusion.approve(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        run_id=run.id,
    )
    await db.commit()
    await _expect(api, crew, Turn.AUTHOR, {product}, Status.CONCLUDED)


async def test_another_team_sees_no_card_and_the_owner_sees_every_team(
    api: AsyncClient, analysable: Crew
) -> None:
    test_id = str(analysable.scene.test_id)
    await sign_in(api, analysable.other_team)
    board = (await api.get(f"{API}/tests")).json()
    assert test_id not in [card["id"] for column in board["columns"] for card in column["tests"]]
    card = await _card(api, analysable, analysable.owner)
    assert card["id"] == test_id
