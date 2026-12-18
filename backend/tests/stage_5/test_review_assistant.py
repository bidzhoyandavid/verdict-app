"""Ассистент на проверке дизайна (R3) и предрасчёт после его правок в дизайне."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_3.conftest import demo_connection
from tests.stage_5.test_review import Scene, build_scene, latest, send_back, submit, take
from verdict.config import Settings
from verdict.core.errors import ConflictError, ForbiddenError
from verdict.modules.assistant import design
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant.tools import ToolCallContext
from verdict.modules.tests import review
from verdict.modules.tests import service as tests

pytestmark = pytest.mark.stage_5


@pytest.fixture
async def scene(db: AsyncSession) -> Scene:
    scene = await build_scene(db)
    version = await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={"baseline_value": 0.1, "units_per_day": 4000},
    )
    await tests.recompute(db, version=version)
    await db.commit()
    return scene


def context(scene: Scene, actor_id: uuid.UUID) -> ToolCallContext:
    return ToolCallContext(
        company_id=scene.company_id, test_id=scene.test_id, actor_id=actor_id, locale="ru"
    )


async def say(db: AsyncSession, scene: Scene, actor_id: uuid.UUID) -> uuid.UUID:
    message_id = await assistant.send_message(
        db,
        company_id=scene.company_id,
        test_id=scene.test_id,
        actor_id=actor_id,
        text="Почему не CUPED?",
    )
    await db.commit()
    return message_id


async def test_who_talks_to_the_assistant_follows_the_status(
    db: AsyncSession, scene: Scene
) -> None:
    await say(db, scene, scene.product_id)
    with pytest.raises(ForbiddenError):
        await say(db, scene, scene.first_id)

    await submit(db, scene)
    with pytest.raises(ConflictError) as failure:
        await say(db, scene, scene.first_id)
    assert failure.value.code == "review_not_taken"

    await take(db, scene, scene.first_id)
    await say(db, scene, scene.first_id)
    with pytest.raises(ForbiddenError):
        await say(db, scene, scene.product_id)
    with pytest.raises(ConflictError):
        await say(db, scene, scene.second_id)

    await send_back(db, scene, scene.first_id)
    await say(db, scene, scene.product_id)


async def test_a_queued_step_does_not_outlive_the_review(db: AsyncSession, scene: Scene) -> None:
    """Шаг ждал очереди, а тест уже вернули: говорить от имени аналитика поздно."""
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await say(db, scene, scene.first_id)
    await send_back(db, scene, scene.first_id)

    with pytest.raises(ForbiddenError):
        await assistant.advance(
            db,
            None,  # type: ignore[arg-type]
            request=assistant.StepRequest(
                company_id=scene.company_id, test_id=scene.test_id, actor_id=scene.first_id
            ),
        )


async def test_in_review_the_plan_is_proposed_not_written(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    test = await tests.get_test(db, company_id=scene.company_id, test_id=scene.test_id)

    names = {spec.name for spec in assistant.build_toolbox(test, settings=settings).specs}
    assert "propose_plan_change" in names
    assert "update_plan_field" not in names

    system = await assistant.build_prompt(db, test=test, locale="ru")
    assert "design review" in system
    assert "sample_total" in system


async def test_proposal_changes_nothing_until_the_analyst_applies_it(
    db: AsyncSession, scene: Scene
) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    before = await latest(db, scene)

    proposal: dict[str, Any] = json.loads(
        await design.propose_plan_change(
            db,
            context(scene, scene.first_id),
            {"changes": {"expected_effect": 0.1, "method": "z-тест"}},
        )
    )
    await db.commit()

    assert (await latest(db, scene)).id == before.id
    assert proposal["version_id"] == str(before.id)
    assert proposal["answers"] == {"expected_effect": 0.1}
    assert proposal["fields"] == {"method": "z-тест"}

    version, changes = await review.edit_plan(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        version_id=uuid.UUID(proposal["version_id"]),
        fields=proposal["fields"],
        answers=proposal["answers"],
    )
    # Применили ровно то, что показали, включая числа.
    assert [(item.field, item.after) for item in changes] == [
        (item["field"], item["after"]) for item in proposal["changes"]
    ]
    assert version.number == before.number + 1


async def test_assistant_edit_keeps_the_estimate_alive(db: AsyncSession, scene: Scene) -> None:
    before = (await latest(db, scene)).estimate["sample_total"]

    answer = json.loads(
        await design.update_plan_field(
            db, context(scene, scene.product_id), {"field": "expected_effect", "value": 0.1}
        )
    )

    version = await latest(db, scene)
    assert version.estimate["sample_total"] < before
    assert answer["estimate"]["sample_total"] == version.estimate["sample_total"]


async def test_assistant_learns_why_there_is_no_estimate(db: AsyncSession, scene: Scene) -> None:
    """Число записано, но посчитать нельзя: поле остаётся, причина видна модели."""
    answer = json.loads(
        await design.update_plan_field(
            db, context(scene, scene.product_id), {"field": "baseline_value", "value": 1.5}
        )
    )

    assert answer["estimate_error"] == "power_needs_baseline"
    version = await latest(db, scene)
    assert (version.plan["baseline_value"], version.estimate) == (1.5, {})


async def test_baseline_from_a_query_is_linked_to_it_by_code(
    db: AsyncSession, scene: Scene, settings: Settings
) -> None:
    await demo_connection(db, settings, scene.company_id)
    who = context(scene, scene.product_id)
    done = json.loads(
        await design.run_query(
            db,
            who,
            {
                "sql": "SELECT avg(CASE WHEN status = 'paid' THEN 1.0 ELSE 0.0 END) AS value "
                "FROM shop.orders"
            },
            settings=settings,
        )
    )
    value = done["aggregates"]["value"]

    await design.update_plan_field(db, who, {"field": "baseline_value", "value": round(value, 4)})
    assert str((await latest(db, scene)).baseline_run_id) == done["run_id"]

    # Число не из запроса — ссылки нет.
    await design.update_plan_field(db, who, {"field": "baseline_value", "value": 0.77})
    assert (await latest(db, scene)).baseline_run_id is None
