"""Правки аналитика, разница версий и сбор фактов для предупреждений (R2, R3, S9b-3)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_5.test_review import (
    Scene,
    add_sql,
    add_test,
    approve,
    build_scene,
    latest,
    submit,
    take,
)
from verdict.core.errors import ConflictError, NotFoundError
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft
from verdict.modules.tests import models, review
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import TestStatus as Status
from verdict.modules.tests.plan_diff import Change, ChangeGroup
from verdict.modules.tests.service import TestDraft as NewTest

pytestmark = pytest.mark.stage_5


@pytest.fixture
async def scene(db: AsyncSession) -> Scene:
    """Тест с настоящим предрасчётом: базовое значение и трафик в плане."""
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


async def edit(
    db: AsyncSession,
    scene: Scene,
    actor_id: uuid.UUID,
    *,
    fields: dict[str, Any] | None = None,
    answers: dict[str, Any] | None = None,
) -> tuple[models.TestPlanVersion, list[Change]]:
    current = await latest(db, scene)
    result = await review.edit_plan(
        db,
        company_id=scene.company_id,
        actor_id=actor_id,
        test_id=scene.test_id,
        version_id=current.id,
        fields=fields or {},
        answers=answers,
    )
    await db.commit()
    return result


async def test_reviewer_edit_is_a_new_version_with_new_numbers(
    db: AsyncSession, scene: Scene
) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    submitted = await latest(db, scene)
    before = dict(submitted.estimate)

    version, changes = await edit(db, scene, scene.first_id, answers={"expected_effect": 0.1})

    assert version.number == submitted.number + 1
    assert version.created_by == scene.first_id
    assert version.estimate["sample_total"] < before["sample_total"]
    # Отправленная автором версия осталась какой была.
    assert (submitted.estimate, submitted.answers["expected_effect"]) == (before, 0.05)
    plan = [change for change in changes if change.group is ChangeGroup.PLAN]
    assert plan == [Change(ChangeGroup.PLAN, "expected_effect", 0.05, 0.1)]
    assert "sample_total" in {c.field for c in changes if c.group is ChangeGroup.ESTIMATE}


async def test_an_answer_replaces_the_same_plan_field(db: AsyncSession, scene: Scene) -> None:
    """`variants` лежит и в плане, и в ответах: правка ответа обязана подействовать."""
    await submit(db, scene)
    await take(db, scene, scene.first_id)

    version, _ = await edit(db, scene, scene.first_id, answers={"variants": 3})

    assert "variants" not in version.plan
    assert version.estimate["comparisons"] == 2


async def test_only_the_one_who_took_the_review_edits(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    with pytest.raises(ConflictError) as failure:
        await edit(db, scene, scene.first_id, answers={"variants": 3})
    assert failure.value.code == "review_not_taken"

    await take(db, scene, scene.first_id)
    with pytest.raises(ConflictError) as failure:
        await edit(db, scene, scene.second_id, answers={"variants": 3})
    assert failure.value.code == "review_taken"


async def test_an_empty_edit_is_refused(db: AsyncSession, scene: Scene) -> None:
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    with pytest.raises(ConflictError) as failure:
        await edit(db, scene, scene.first_id, answers={"expected_effect": 0.05})
    assert failure.value.code == "plan_unchanged"


async def test_reviewer_cannot_sign_a_plan_they_left_without_numbers(
    db: AsyncSession, scene: Scene
) -> None:
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await edit(db, scene, scene.first_id, fields={"baseline_value": None})

    with pytest.raises(ConflictError) as failure:
        await approve(db, scene, scene.first_id)
    assert failure.value.code == "review_not_ready"


async def test_approval_signs_the_edited_version(db: AsyncSession, scene: Scene) -> None:
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    version, _ = await edit(db, scene, scene.first_id, fields={"method": "z-тест долей"})
    assert version.frozen_at is None

    approval = await approve(db, scene, scene.first_id)

    assert approval.plan_version_id == version.id
    assert version.frozen_at is not None


async def test_changes_between_any_two_versions(db: AsyncSession, scene: Scene) -> None:
    async def fields(number: int, against: int | None = None) -> set[str]:
        changes = await tests.plan_changes(
            db,
            company_id=scene.company_id,
            test_id=scene.test_id,
            number=number,
            against=against,
        )
        return {change.field for change in changes if change.group is ChangeGroup.PLAN}

    await submit(db, scene)
    await take(db, scene, scene.first_id)
    await edit(db, scene, scene.first_id, fields={"method": "z-тест"})
    await edit(db, scene, scene.first_id, fields={"notes": "Проверить выгрузку"})

    assert await fields(4) == {"notes"}
    assert await fields(4, against=2) == {"method", "notes"}
    # У первой версии сравнивать не с чем.
    assert await fields(1) == set()
    with pytest.raises(NotFoundError):
        await fields(9)
    with pytest.raises(NotFoundError):
        await fields(4, against=9)


async def test_changing_the_metric_drops_its_numbers(db: AsyncSession, scene: Scene) -> None:
    """Предрасчёт прежней метрики не должен уйти на проверку под новой."""
    metric = await catalog.create_metric(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        draft=MetricDraft(
            name=f"Средний чек {uuid.uuid4().hex[-8:]}",
            unit=MetricUnit.USER,
            metric_type=MetricType.MEAN,
            direction=MetricDirection.UP,
            definition="Средний чек",
        ),
    )
    test = await tests.get_test(db, company_id=scene.company_id, test_id=scene.test_id)

    async def save(metric_id: uuid.UUID) -> None:
        await tests.update_form(
            db,
            company_id=scene.company_id,
            actor_id=scene.product_id,
            test_id=scene.test_id,
            draft=NewTest(
                name=test.name,
                team_id=scene.team_id,
                change=test.change,
                hypothesis=test.hypothesis,
                primary_metric_id=metric_id,
            ),
        )
        await db.commit()

    await save(scene.metric_id)
    assert (await latest(db, scene)).number == 2, "та же метрика — план не трогаем"

    await save(metric.id)
    version = await latest(db, scene)
    assert (version.number, version.estimate) == (3, {})
    assert "baseline_value" not in version.plan
    assert version.answers["expected_effect"] == 0.05
    with pytest.raises(ConflictError) as failure:
        await submit(db, scene)
    assert failure.value.code == "review_not_ready"


async def test_attention_reads_the_plan_and_the_catalog(db: AsyncSession, scene: Scene) -> None:
    other_id = await add_test(db, scene, scene.product_id)
    other = await tests.get_test(db, company_id=scene.company_id, test_id=other_id)
    # Напрямую: путь до «идёт» — этап 6, здесь нужен только идущий сосед.
    other.status = Status.RUNNING
    await submit(db, scene)

    found = {
        item.code.value: item
        for item in await review.find_attention(
            db, company_id=scene.company_id, test_id=scene.test_id
        )
    }
    assert set(found) >= {"metric_sql_unverified", "overlap"}
    assert found["overlap"].details["tests"][0]["name"] == other.title

    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    other.status = Status.DECIDED
    await db.commit()
    codes = {
        item.code.value
        for item in await review.find_attention(
            db, company_id=scene.company_id, test_id=scene.test_id
        )
    }
    assert "similar_test" in codes
    assert not codes & {"metric_sql_unverified", "overlap"}


async def test_attention_notices_sql_changed_after_submit(db: AsyncSession, scene: Scene) -> None:
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await add_sql(db, scene, "select 2 as unit_id, 1 as value", verified=True)

    found = await review.find_attention(db, company_id=scene.company_id, test_id=scene.test_id)
    assert "metric_sql_changed" in {item.code.value for item in found}


async def test_attention_and_changes_stay_inside_the_company(
    db: AsyncSession, scene: Scene
) -> None:
    other = await build_scene(db)
    with pytest.raises(NotFoundError):
        await review.find_attention(db, company_id=other.company_id, test_id=scene.test_id)
    with pytest.raises(NotFoundError):
        await tests.plan_changes(db, company_id=other.company_id, test_id=scene.test_id, number=1)
