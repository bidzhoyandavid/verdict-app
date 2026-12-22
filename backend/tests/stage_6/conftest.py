"""Команда с автором, одобряющими и посторонними — та же, что у проверки дизайна."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_5.test_review import add_sql, approve, submit, take
from tests.stage_5.test_review_api import Crew, crew
from verdict.modules.tests import service as tests

__all__ = ["crew"]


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
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await approve(db, scene, scene.first_id)
    return crew
