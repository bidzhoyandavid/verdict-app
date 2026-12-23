"""История тестов (S16-h, N5; этап 9, шаг 3).

Контрольный набор ТЗ 17.11: фильтр по названию и гипотезе, метрике, команде,
решению и периоду; эффект — те же числа, что в анализе, по которому решали;
сводка по метрике; удалённые не показываются, но хранятся; аналитик чужой
команды не видит, владелец видит все.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import API, Crew
from tests.stage_8.test_decision import _concluded, _decide
from verdict.config import Settings
from verdict.modules.analysis import service as analysis
from verdict.modules.history.schemas import EffectOut, HistoryRowOut
from verdict.modules.history.service import _summary
from verdict.modules.tests import models
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import DecisionKind

pytestmark = pytest.mark.stage_9

REASON = "Эффекта нет, кнопка ломает вёрстку"


async def _decided(api: AsyncClient, db: AsyncSession, crew: Crew, settings: Settings) -> str:
    run_id = await _concluded(db, crew, settings)
    await sign_in(api, crew.product)
    body = {"run_id": run_id, "kind": "no_ship", "reason": REASON}
    assert (await _decide(api, crew, body)).status_code == 201
    return run_id


async def _rows(api: AsyncClient, **params: Any) -> list[dict[str, Any]]:
    response = await api.get(f"{API}/history", params=params)
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()["rows"]
    return rows


async def test_a_decided_test_shows_its_decision_and_the_analysis_numbers(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run_id = await _decided(api, db, analysable, settings)

    [row] = await _rows(api)
    assert row["test_id"] == str(analysable.scene.test_id)
    assert row["decision"] == "no_ship"
    assert row["reason"] == REASON
    assert row["primary_metric_id"] == str(analysable.scene.metric_id)

    [results] = (
        await analysis.results_of(
            db, company_id=analysable.scene.company_id, run_ids=[uuid.UUID(run_id)]
        )
    ).values()
    assert row["verdict"] == results["verdict"]["code"]
    [primary] = [item for item in results["metrics"] if item["role"] == "primary"]
    [comparison] = primary["comparisons"]
    assert row["effect"]["variant"] == comparison["variant"]
    assert row["effect"]["relative_lift"] == comparison["relative_lift"]
    assert row["effect"]["ci_low"] == comparison["ci_low"]


async def test_filters_narrow_the_history(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _decided(api, db, analysable, settings)
    test = await tests.get_test(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    word = test.name.split()[0].upper()
    today = datetime.now(UTC).date()

    assert len(await _rows(api, q=word)) == 1
    assert await _rows(api, q="никогда такого не было") == []
    # «%» — буква, а не «что угодно».
    assert await _rows(api, q="%") == []
    assert len(await _rows(api, decision="no_ship")) == 1
    assert await _rows(api, decision="ship") == []
    assert await _rows(api, metric_id=str(uuid.uuid4())) == []
    assert len(await _rows(api, date_from=str(today - timedelta(days=1)))) == 1
    assert await _rows(api, date_to=str(today - timedelta(days=2))) == []

    response = await api.get(
        f"{API}/history", params={"metric_id": str(analysable.scene.metric_id)}
    )
    assert response.json()["summary"] == {
        "metric_id": str(analysable.scene.metric_id),
        "tests": 1,
        "shipped": 0,
        "typical_lift": None,
    }
    assert (await api.get(f"{API}/history")).json()["summary"] is None


async def test_deleted_tests_leave_the_history_but_stay_stored(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _decided(api, db, analysable, settings)
    await tests.archive_test(
        db,
        company_id=analysable.scene.company_id,
        actor_id=analysable.scene.product_id,
        test_id=analysable.scene.test_id,
    )
    await db.commit()
    assert await _rows(api) == []
    found = await tests.decided_tests(db, company_id=analysable.scene.company_id, team_ids=None)
    assert found == []
    # Строка теста на месте: помечена, а не стёрта.
    db.expire_all()
    stored = await db.scalar(select(models.Test).where(models.Test.id == analysable.scene.test_id))
    assert stored is not None
    assert stored.deleted_at is not None


async def test_another_team_and_company_see_nothing_and_the_owner_sees_all(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _decided(api, db, analysable, settings)
    for user in (analysable.other_team, analysable.stranger):
        await sign_in(api, user)
        assert await _rows(api) == []
        assert await _rows(api, team_id=str(analysable.scene.team_id)) == []
    await sign_in(api, analysable.owner)
    assert len(await _rows(api)) == 1
    assert len(await _rows(api, team_id=str(analysable.scene.team_id))) == 1


async def test_sign_in_is_required(api: AsyncClient) -> None:
    assert (await api.get(f"{API}/history")).status_code == 401


def test_the_typical_lift_is_the_median_of_shipped_tests() -> None:
    def row(kind: DecisionKind, lift: float | None) -> HistoryRowOut:
        effect = EffectOut(
            variant="treatment",
            absolute_diff=None,
            relative_lift=lift,
            ci_low=None,
            ci_high=None,
            significant=None,
        )
        return HistoryRowOut(
            test_id=uuid.uuid4(),
            code=None,
            name="x",
            team_id=uuid.uuid4(),
            primary_metric_id=None,
            decision=kind,
            reason="x",
            decided_at=datetime.now(UTC),
            verdict=None,
            effect=effect,
        )

    rows = [
        row(DecisionKind.SHIP, 0.10),
        row(DecisionKind.SHIP, 0.40),
        row(DecisionKind.SHIP, 0.20),
        row(DecisionKind.SHIP, None),
        # Не выкатили — в «типичный эффект выигравших» не входит.
        row(DecisionKind.NO_SHIP, 0.90),
    ]
    summary = _summary(uuid.uuid4(), rows)
    assert (summary.tests, summary.shipped) == (5, 4)
    assert summary.typical_lift == pytest.approx(0.20)
