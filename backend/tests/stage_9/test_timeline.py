"""Полная история теста (H1, S17; этап 9, шаг 4).

Лента по времени: версии плана, одобрения и возвраты с комментариями, оба
прогона анализа (вернули — пересчитали) с запросами и итогом, решение. Видят
все, кто видит тест; другая команда и компания — нет.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import csrf
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import Crew
from tests.stage_7.conftest import longer
from tests.stage_8.test_conclusion import _approve
from tests.stage_8.test_decision import _decide
from tests.stage_8.test_report import _done
from verdict.config import Settings

pytestmark = pytest.mark.stage_9

QUESTION = "Почему без среза по платформе? Проверьте iOS отдельно."
REASON = "Эффекта нет — не выкатываем"


async def _history(api: AsyncClient, crew: Crew) -> list[dict[str, Any]]:
    response = await api.get(f"{crew.url}/timeline")
    assert response.status_code == 200, response.text
    events: list[dict[str, Any]] = response.json()
    return events


async def test_the_whole_life_of_a_test_in_order(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    await longer(db, analysable)
    first = str((await _done(db, analysable, settings)).id)
    await sign_in(api, analysable.first)
    returned = await api.post(
        f"{analysable.url}/conclusion/return",
        json={"run_id": first, "comment": QUESTION},
        headers=csrf(api),
    )
    assert returned.status_code == 200, returned.text
    second = str((await _done(db, analysable, settings)).id)
    assert (await _approve(api, analysable, {"run_id": second})).status_code == 200
    await sign_in(api, analysable.product)
    decided = await _decide(
        api, analysable, {"run_id": second, "kind": "no_ship", "reason": REASON}
    )
    assert decided.status_code == 201, decided.text

    events = await _history(api, analysable)
    times = [event["at"] for event in events]
    assert times == sorted(times)

    # Хвост ленты — то, что произошло на этом тесте после запуска.
    tail = [
        (event["kind"], event["run_id"], event["approval_decision"] or event["decision"])
        for event in events
        if event["kind"] != "plan_version"
        and not (event["kind"] == "approval" and event["approval_kind"] == "design")
    ]
    assert tail == [
        ("analysis", first, None),
        ("approval", first, "returned"),
        ("analysis", second, None),
        ("approval", second, "approved"),
        ("decision", second, "no_ship"),
    ]

    [question] = [event for event in events if event["approval_decision"] == "returned"]
    assert question["comment"] == QUESTION
    assert question["actor_id"] == str(scene.first_id)
    [decision] = [event for event in events if event["kind"] == "decision"]
    assert decision["reason"] == REASON
    assert decision["actor_id"] == str(scene.product_id)

    runs = [event for event in events if event["kind"] == "analysis"]
    for run in runs:
        assert run["purpose"] == "analysis"
        assert run["status"] == "done"
        assert run["verdict"]
        # Запрос метрики к хранилищу — тот, что выполнили, не пересказ.
        [query] = run["queries"]
        assert query["status"] == "done"
        assert "select" in query["sql"].lower()

    # Начало ленты — план и его одобрение до запуска.
    assert events[0]["kind"] == "plan_version"
    design = [event for event in events if event["approval_kind"] == "design"]
    assert design
    assert design[-1]["approval_decision"] == "approved"
    assert design[-1]["plan_version"] is not None


async def test_everyone_who_sees_the_test_reads_it_and_nobody_else(
    api: AsyncClient, analysable: Crew
) -> None:
    for user in (analysable.product, analysable.first, analysable.owner):
        await sign_in(api, user)
        assert (await _history(api, analysable))[0]["kind"] == "plan_version"
    for user in (analysable.other_team, analysable.stranger):
        await sign_in(api, user)
        assert (await api.get(f"{analysable.url}/timeline")).status_code == 404
