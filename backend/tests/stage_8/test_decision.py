"""Решение команды (S14; этап 8, шаг 5; V8, правило 15.3).

Контрольный набор ТЗ 17.10: решение недоступно до одобрения вывода; решают
автор, аналитик, владелец — с обоснованием; «выкатить» после досрочной
остановки — только аналитиком; «продлить» — новая версия плана с повторным
одобрением, после него тот же тест снова идёт (ADR-0008); письмо «решение
принято»; изоляция компаний.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import csrf
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import Crew
from tests.stage_5.test_review_letters import sent_to
from tests.stage_6.test_launch import load
from tests.stage_7.conftest import longer
from tests.stage_8.test_report import _done
from verdict.config import Settings
from verdict.modules.analysis import conclusion
from verdict.modules.notify.models import NotificationKind
from verdict.modules.tests import launch
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_8


async def _concluded(db: AsyncSession, crew: Crew, settings: Settings) -> str:
    """Тест с одобренным выводом; возвращает id анализа."""
    await longer(db, crew)
    run = await _done(db, crew, settings)
    run_id = run.id
    await conclusion.approve(
        db,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.first_id,
        test_id=crew.scene.test_id,
        run_id=run_id,
    )
    await db.commit()
    assert (await load(db, crew.scene)).status == Status.CONCLUDED
    return str(run_id)


async def _decide(api: AsyncClient, crew: Crew, body: Mapping[str, object]) -> Response:
    return await api.post(f"{crew.url}/decision", json=body, headers=csrf(api))


async def test_the_author_decides_with_a_reason_and_the_reviewer_hears(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run_id = await _concluded(db, analysable, settings)
    await sign_in(api, analysable.product)

    state = (await api.get(f"{analysable.url}/decision")).json()
    assert state["can_decide"] is True
    assert state["history"] == []

    empty = await _decide(api, analysable, {"run_id": run_id, "kind": "no_ship", "reason": ""})
    assert empty.status_code == 422
    response = await _decide(
        api, analysable, {"run_id": run_id, "kind": "no_ship", "reason": "Эффекта нет"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["decided_by"]["id"] == str(analysable.product.id)

    db.expire_all()
    assert (await load(db, scene)).status == Status.DECIDED
    # Решивший сам себе не пишет: письмо — проверявшему вывод.
    assert await sent_to(db, scene, NotificationKind.TEST_DECIDED) == {scene.first_id}

    state = (await api.get(f"{analysable.url}/decision")).json()
    assert state["can_decide"] is False
    [made] = state["history"]
    assert made["kind"] == "no_ship"
    assert made["reason"] == "Эффекта нет"
    assert made["analysis_run_id"] == run_id


async def test_no_decision_before_the_conclusion_is_approved(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await longer(db, analysable)
    run = await _done(db, analysable, settings)
    await sign_in(api, analysable.product)
    assert (await api.get(f"{analysable.url}/decision")).json()["can_decide"] is False
    response = await _decide(
        api, analysable, {"run_id": str(run.id), "kind": "no_ship", "reason": "Рано"}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "decision_not_due"


async def test_shipping_after_an_early_stop_is_the_analysts_call(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    # Демо-тест остановлен досрочно, вывод — не «выкатывать»: аналитик его не решал.
    run_id = await _concluded(db, analysable, settings)
    body = {"run_id": run_id, "kind": "ship", "reason": "Хотим выкатить"}

    await sign_in(api, analysable.product)
    assert (await api.get(f"{analysable.url}/decision")).json()["ship_needs_analyst"] is True
    refused = await _decide(api, analysable, body)
    assert refused.status_code == 403
    assert refused.json()["code"] == "decision_early_ship"

    await sign_in(api, analysable.first)
    assert (await api.get(f"{analysable.url}/decision")).json()["ship_needs_analyst"] is False
    assert (await _decide(api, analysable, body)).status_code == 201


async def test_strangers_cannot_decide(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run_id = await _concluded(db, analysable, settings)
    body = {"run_id": run_id, "kind": "no_ship", "reason": "Чужое"}
    await sign_in(api, analysable.stranger)
    assert (await _decide(api, analysable, body)).status_code == 404
    await sign_in(api, analysable.other_team)
    assert (await _decide(api, analysable, body)).status_code == 404
    assert (await load(db, analysable.scene)).status == Status.CONCLUDED


async def test_extending_asks_for_a_new_plan_and_the_same_test_runs_again(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run_id = await _concluded(db, analysable, settings)
    await sign_in(api, analysable.product)
    days = (await api.get(f"{analysable.url}/decision")).json()["duration_days"]
    assert days

    shorter = await _decide(
        api,
        analysable,
        {"run_id": run_id, "kind": "extend", "reason": "Мало", "duration_days": days},
    )
    assert shorter.status_code == 409
    assert shorter.json()["code"] == "extend_not_longer"

    longer_by = days + 30
    response = await _decide(
        api,
        analysable,
        {"run_id": run_id, "kind": "extend", "reason": "Мало данных", "duration_days": longer_by},
    )
    assert response.status_code == 201, response.text
    change_id = uuid.UUID(response.json()["plan_change_id"])
    assert change_id

    # Пока новую версию не одобрили — тест ждёт, решать снова нельзя.
    db.expire_all()
    test = await load(db, scene)
    assert test.status == Status.CONCLUDED
    state = (await api.get(f"{analysable.url}/decision")).json()
    assert state["extension_pending"] is True
    assert state["can_decide"] is False

    now = datetime.now(UTC)
    await launch.approve_change(
        db,
        company_id=scene.company_id,
        actor_id=scene.second_id,
        test_id=scene.test_id,
        change_id=change_id,
        now=now,
    )
    await db.commit()
    db.expire_all()
    test = await load(db, scene)
    assert test.status == Status.RUNNING
    # Прежняя остановка больше не конец теста: новый анализ — до новой даты.
    assert test.stopped_at is None
    assert test.stop_reason is None
    assert test.started_on is not None
    assert test.planned_stop == test.started_on + timedelta(days=longer_by)


async def test_a_refused_extension_lets_the_team_decide_again(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run_id = await _concluded(db, analysable, settings)
    await sign_in(api, analysable.product)
    days = (await api.get(f"{analysable.url}/decision")).json()["duration_days"]
    response = await _decide(
        api,
        analysable,
        {"run_id": run_id, "kind": "extend", "reason": "Ещё неделю", "duration_days": days + 7},
    )
    change_id = uuid.UUID(response.json()["plan_change_id"])

    await launch.return_change(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        change_id=change_id,
        comment="Данных хватает",
        now=datetime.now(UTC),
    )
    await db.commit()
    db.expire_all()
    assert (await load(db, scene)).status == Status.CONCLUDED
    assert (await api.get(f"{analysable.url}/decision")).json()["can_decide"] is True
    again = await _decide(api, analysable, {"run_id": run_id, "kind": "no_ship", "reason": "Ок"})
    assert again.status_code == 201
