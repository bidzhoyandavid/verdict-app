"""Общие фикстуры этапа 7: витрина и люди этапа 3, команда проверки этапа 5,
и тест, остановленный и готовый к анализу."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_3.conftest import demo_connection, people
from tests.stage_5.test_review import add_sql, approve, submit, take
from tests.stage_5.test_review_api import Crew, crew
from tests.stage_6.test_launch import load, start, stop
from verdict.config import Settings
from verdict.modules.tests import service as tests

__all__ = ["analysable", "crew", "files_dir", "longer", "people"]

# Назначения витрины демо: 2000 пользователей поровну в control и variant.
# Без колонки времени: число единиц не зависит от того, в котором часу идёт тест.
ASSIGNMENTS: dict[str, Any] = {
    "assignment_table": "shop.experiment_assignment",
    "assignment_unit_column": "user_id",
    "assignment_variant_column": "variant",
    "assignment_experiment_column": "experiment",
    "experiment_key": "checkout-2026",
    "control_variant": "control",
}
# Доля пользователей с оплаченным заказом за период теста: строка на пользователя.
METRIC_SQL = (
    "SELECT user_id AS unit_id, max(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) AS value "
    "FROM shop.orders WHERE created_at >= {start} AND created_at < {end} GROUP BY user_id"
)


@pytest.fixture(autouse=True)
def files_dir(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Файлы теста — во временном каталоге, а не в `data/` рабочей копии."""
    monkeypatch.setattr(settings, "files_dir", str(tmp_path / "files"))
    return tmp_path / "files"


@pytest.fixture
async def analysable(db: AsyncSession, settings: Settings, crew: Crew) -> Crew:
    """Тест с назначениями в плане: одобрен, запущен сегодня и остановлен досрочно."""
    return await stopped(db, settings, crew, ASSIGNMENTS)


async def stopped(db: AsyncSession, settings: Settings, crew: Crew, fields: dict[str, Any]) -> Crew:
    scene = crew.scene
    await demo_connection(db, settings, scene.company_id)
    version = await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={"baseline_value": 0.1, "units_per_day": 8300, **fields},
    )
    await tests.recompute(db, version=version)
    await add_sql(db, scene, METRIC_SQL, verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await approve(db, scene, scene.first_id)
    await start(db, scene)
    await stop(db, scene)
    return crew


async def longer(db: AsyncSession, crew: Crew, days: int = 10) -> None:
    """Демо-тест остановлен в день запуска; окну нужен период длиннее суток."""
    test = await load(db, crew.scene)
    test.started_on = (datetime.now(UTC) - timedelta(days=days)).date()
    await db.commit()
