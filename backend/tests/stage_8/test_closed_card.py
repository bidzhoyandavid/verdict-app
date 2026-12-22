"""Карточка завершённого теста (S17; этап 8, шаг 6).

S17 — режим чтения S12 и S14: после решения всё, из чего складывается карточка
(план и его версии, подписи, ход теста, задача, отчёт, решение, переписка),
открыто каждому, кто видит тест, а менять уже нечего — ни одна правка не
проходит. Чужая компания и чужая команда не видят карточку вовсе.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import csrf
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import Crew
from tests.stage_6.test_launch import load
from tests.stage_8.test_decision import _concluded, _decide
from verdict.config import Settings
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_8

# Из чего собирается карточка: всё это читает экран S17.
READS = [
    "",
    "/review",
    "/plan/versions",
    "/run",
    "/dev-task",
    "/report",
    "/decision",
    "/messages",
]


def _writes(version_id: str, run_id: str) -> list[tuple[str, str, dict[str, Any]]]:
    """Правки с корректным телом: отказ должен прийти из-за статуса, а не из-за 422."""
    return [
        ("PATCH", "/plan", {"fields": {"hypothesis": "Новая"}}),
        ("PUT", "/dev-task", {"revision": 0, "summary": "Новая задача"}),
        ("POST", "/messages", {"text": "Что дальше?"}),
        ("POST", "/stop", {"reason": "not_needed", "details": "Поздно"}),
        (
            "POST",
            "/plan-changes",
            {"version_id": version_id, "fields": {"duration_days": 90}, "reason": "Ещё"},
        ),
        ("POST", "/conclusion/approve", {"run_id": run_id}),
        ("POST", "/conclusion/return", {"run_id": run_id, "comment": "Ещё раз"}),
        ("POST", "/decision", {"run_id": run_id, "kind": "ship", "reason": "Передумали"}),
    ]


async def _decided(api: AsyncClient, db: AsyncSession, crew: Crew, settings: Settings) -> str:
    run_id = await _concluded(db, crew, settings)
    await sign_in(api, crew.product)
    body = {"run_id": run_id, "kind": "no_ship", "reason": "Эффекта нет"}
    assert (await _decide(api, crew, body)).status_code == 201
    assert (await load(db, crew.scene)).status == Status.DECIDED
    return run_id


async def test_the_whole_team_reads_the_closed_card(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _decided(api, db, analysable, settings)
    for user in (analysable.owner, analysable.product, analysable.first, analysable.second):
        await sign_in(api, user)
        for path in READS:
            response = await api.get(analysable.url + path)
            assert response.status_code == 200, (user.role, path, response.text)

    # Решение и его обоснование — на карточке, решать заново нельзя никому.
    state = (await api.get(f"{analysable.url}/decision")).json()
    assert state["can_decide"] is False
    assert [item["reason"] for item in state["history"]] == ["Эффекта нет"]
    # Подписи всех видов — в одной истории: дизайн и вывод.
    kinds = {
        item["kind"] for item in (await api.get(f"{analysable.url}/review")).json()["approvals"]
    }
    assert {"design", "conclusion"} <= kinds
    assert (await api.get(f"{analysable.url}/dev-task")).json()["can_edit"] is False


async def test_nothing_changes_after_the_decision(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run_id = await _decided(api, db, analysable, settings)
    version_id = (await api.get(analysable.url)).json()["plan"]["id"]
    for user in (analysable.owner, analysable.product, analysable.first):
        await sign_in(api, user)
        for method, path, body in _writes(version_id, run_id):
            response = await api.request(
                method, analysable.url + path, json=body, headers=csrf(api)
            )
            assert response.status_code in (403, 409), (user.role, method, path, response.text)
    db.expire_all()
    assert (await load(db, analysable.scene)).status == Status.DECIDED


async def test_another_company_and_another_team_see_no_card(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _decided(api, db, analysable, settings)
    for user in (analysable.stranger, analysable.other_team):
        await sign_in(api, user)
        for path in READS:
            response = await api.get(analysable.url + path)
            assert response.status_code == 404, (user.role, path)
