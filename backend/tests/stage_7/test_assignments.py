"""Назначения в плане и план сравнений (этап 7, шаг 3).

Контрольный набор: поля назначений — только простые идентификаторы; метод и
поправки выбирает код и замораживает с версией; «Проверить назначения» идёт
обычным путём запроса к хранилищу и отдаёт только числа по вариантам; выводы
(«нет контроля», «единицы в двух вариантах») делает код; проверяет автор на
дизайне или взявший проверку, чужая компания теста не видит.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_2.test_adapters import ch, pg
from tests.stage_3.conftest import demo_connection
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review import (
    Scene,
    add_sql,
    approve,
    build_scene,
    latest,
    submit,
    take,
)
from tests.stage_5.test_review_api import Crew
from verdict.config import Settings
from verdict.core.errors import AppError, ConflictError
from verdict.modules.analysis import comparisons
from verdict.modules.analysis.comparisons import MetricRef, Role
from verdict.modules.catalog import service as catalog
from verdict.modules.catalog.models import MetricDirection, MetricType, MetricUnit
from verdict.modules.catalog.service import MetricDraft
from verdict.modules.tests import assignments, attention, review
from verdict.modules.tests import service as tests
from verdict.modules.tests.schemas import validate_plan
from verdict.modules.warehouse import template
from verdict.modules.warehouse.adapters import Limits
from verdict.modules.warehouse.models import Driver, QuerySource, QueryStatus

pytestmark = pytest.mark.stage_7

API = "/api/v1"
ROWS = Limits(timeout_seconds=10, max_result_rows=1_000)

# Витрина демо: 2000 пользователей поровну в control и variant (`warehouse_demo`).
PG_FIELDS: dict[str, Any] = {
    "assignment_table": "shop.experiment_assignment",
    "assignment_unit_column": "user_id",
    "assignment_variant_column": "variant",
    "assignment_experiment_column": "experiment",
    "experiment_key": "checkout-2026",
    "assignment_time_column": "assigned_at",
    "control_variant": "control",
    "segment_columns": ["experiment"],
}
CH_FIELDS: dict[str, Any] = {
    "assignment_table": "shop.events",
    "assignment_unit_column": "user_id",
    "assignment_variant_column": "variant",
    "assignment_experiment_column": "experiment",
    "experiment_key": "checkout-2026",
    "assignment_time_column": "ts",
    "control_variant": "control",
    "segment_columns": ["name"],
}


# --- поля плана ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"assignment_table": "shop.users; DROP TABLE x"},
        {"assignment_unit_column": "id) OR (1=1"},
        {"assignment_variant_column": "variant name"},
        {"segment_columns": ["country", "a-b"]},
        {"segment_columns": [""]},
    ],
)
def test_assignment_names_are_plain_identifiers(fields: dict[str, Any]) -> None:
    with pytest.raises(ConflictError) as failure:
        validate_plan(fields)
    assert failure.value.code == "plan_field_invalid"


def test_assignment_fields_are_kept() -> None:
    assert validate_plan(PG_FIELDS) == PG_FIELDS


@pytest.mark.parametrize(
    ("change", "missing"),
    [
        ({"control_variant": ""}, ["control_variant"]),
        ({"experiment_key": ""}, ["experiment_key"]),
        (
            {"assignment_table": "", "assignment_unit_column": ""},
            ["assignment_table", "assignment_unit_column"],
        ),
    ],
)
def test_missing_fields_are_named(change: dict[str, Any], missing: list[str]) -> None:
    assert assignments.missing({**PG_FIELDS, **change}) == missing


def test_without_experiment_column_the_key_is_not_needed() -> None:
    plan = {**PG_FIELDS, "assignment_experiment_column": "", "experiment_key": ""}
    sql, values = assignments.build_sql(plan)
    assert values == {}
    assert "WHERE" not in sql


def test_incomplete_assignments_are_not_queried() -> None:
    with pytest.raises(ConflictError) as failure:
        assignments.build_sql({**PG_FIELDS, "control_variant": ""})
    assert failure.value.code == "assignments_incomplete"
    with pytest.raises(ConflictError) as failure:
        assignments.build_sql({**PG_FIELDS, "experiment_key": ""})
    assert failure.value.code == "assignments_need_key"


def test_experiment_key_is_a_parameter_not_sql_text() -> None:
    sql, values = assignments.build_sql({**PG_FIELDS, "experiment_key": "x' OR '1'='1"})
    assert "OR '1'" not in sql
    assert "{experiment}" in sql
    assert values == {"experiment": "x' OR '1'='1"}


# --- план сравнений ----------------------------------------------------------------------


def test_method_follows_the_metric_type() -> None:
    plan = comparisons.build(
        [
            MetricRef("a", "proportion", Role.PRIMARY),
            MetricRef("b", "mean", Role.SECONDARY),
            MetricRef("c", "ratio", Role.GUARDRAIL),
        ],
        variants=2,
    )
    assert [item["method"] for item in plan["metrics"]] == [
        "z_test_proportions",
        "welch_t_test",
        "delta_method",
    ]
    assert plan["corrections"] == {
        "primary": "none",
        "secondary": "benjamini_hochberg",
        "guardrail": "benjamini_hochberg",
    }
    assert plan["comparisons_per_metric"] == 1


def test_several_variants_bring_bonferroni_to_the_primary_metric() -> None:
    plan = comparisons.build([MetricRef("a", "proportion", Role.PRIMARY)], variants=3)
    assert plan["corrections"]["primary"] == "bonferroni"
    assert plan["comparisons_per_metric"] == 2


def test_a_metric_in_two_roles_is_counted_once_in_the_higher() -> None:
    plan = comparisons.build(
        [MetricRef("a", "mean", Role.PRIMARY), MetricRef("a", "mean", Role.GUARDRAIL)],
        variants=2,
    )
    assert [(item["metric_id"], item["role"]) for item in plan["metrics"]] == [("a", "primary")]


def test_no_primary_metric_means_no_plan() -> None:
    assert comparisons.build([MetricRef("b", "mean", Role.SECONDARY)], variants=2) == {}


async def test_every_version_carries_its_analysis_plan(db: AsyncSession) -> None:
    scene = await build_scene(db)
    guardrail = await catalog.create_metric(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        draft=MetricDraft(
            name=f"Выручка {uuid.uuid4().hex[-6:]}",
            unit=MetricUnit.USER,
            metric_type=MetricType.MEAN,
            direction=MetricDirection.UP,
            definition="Сумма оплат на пользователя",
        ),
    )
    version = await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={"variants": 3, "guardrail_metric_ids": [str(guardrail.id)]},
    )
    await db.commit()

    assert version.analysis["variants"] == 3
    assert version.analysis["corrections"]["primary"] == "bonferroni"
    assert [(item["role"], item["method"]) for item in version.analysis["metrics"]] == [
        ("primary", "z_test_proportions"),
        ("guardrail", "welch_t_test"),
    ]


async def test_frozen_version_keeps_its_analysis_plan(db: AsyncSession) -> None:
    """Смену типа метрики после одобрения тест не замечает: план застыл с версией."""
    scene = await build_scene(db)
    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    approval = await approve(db, scene, scene.first_id)

    with pytest.raises(DBAPIError, match="read-only"):
        await db.execute(
            text("UPDATE test_plan_version SET analysis = '{}' WHERE id = :id"),
            {"id": approval.plan_version_id},
        )


# --- проверка на данных ------------------------------------------------------------------


async def _fields(db: AsyncSession, scene: Scene, fields: dict[str, Any]) -> None:
    """Правка автора с пересчётом: без предрасчёта тест не отправить."""
    version = await tests.update_plan_fields(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        fields={"baseline_value": 0.1, "units_per_day": 8300, **fields},
    )
    await tests.recompute(db, version=version)
    await db.commit()


async def _check(db: AsyncSession, scene: Scene, settings: Settings, actor_id: uuid.UUID) -> Any:
    verdict = await assignments.start(
        db,
        company_id=scene.company_id,
        actor_id=actor_id,
        test_id=scene.test_id,
        settings=settings,
    )
    await db.commit()
    assert verdict.may_run
    assert await assignments.finish(db, run_id=verdict.run.id, settings=settings) == (
        QueryStatus.DONE
    )
    await db.commit()
    return await assignments.get_run(
        db, company_id=scene.company_id, test_id=scene.test_id, run_id=verdict.run.id
    )


async def test_the_author_checks_assignments_on_data(db: AsyncSession, settings: Settings) -> None:
    scene = await build_scene(db)
    await demo_connection(db, settings, scene.company_id)
    await _fields(db, scene, PG_FIELDS)

    run = await _check(db, scene, settings, scene.product_id)

    assert run.source == QuerySource.ASSIGNMENT_CHECK
    found = run.result_aggregates
    assert found["variants"] == [
        {"variant": "control", "units": 1000, "crossed": 0},
        {"variant": "variant", "units": 1000, "crossed": 0},
    ]
    assert found["units"] == 2000
    assert found["segments"] == {"experiment": 1}
    assert found["first_at"] is not None
    assert found["findings"] == []
    # Наружу — только числа по вариантам: ни одной единицы.
    assert run.result_rows == 2


async def test_findings_are_made_by_code(db: AsyncSession, settings: Settings) -> None:
    scene = await build_scene(db)
    await demo_connection(db, settings, scene.company_id)
    await _fields(db, scene, {**PG_FIELDS, "control_variant": "baseline", "variants": 3})

    run = await _check(db, scene, settings, scene.product_id)

    assert run.result_aggregates["findings"] == ["control_missing", "variants_mismatch"]
    facts = await review.find_attention(db, company_id=scene.company_id, test_id=scene.test_id)
    problem = [item for item in facts if item.code is attention.AttentionCode.ASSIGNMENTS_PROBLEM]
    assert problem[0].details == {"findings": ["control_missing", "variants_mismatch"]}

    # Контроль поправили — проверять заново не нужно: запрос тот же, выводы
    # пересчитываются по сохранённым числам.
    await _fields(db, scene, {"control_variant": "control", "variants": 2})
    codes = {
        item.code
        for item in await review.find_attention(
            db, company_id=scene.company_id, test_id=scene.test_id
        )
    }
    assert attention.AttentionCode.ASSIGNMENTS_PROBLEM not in codes
    assert attention.AttentionCode.ASSIGNMENTS_UNCHECKED not in codes


async def test_a_new_column_needs_a_new_check(db: AsyncSession, settings: Settings) -> None:
    scene = await build_scene(db)
    await demo_connection(db, settings, scene.company_id)
    await _fields(db, scene, PG_FIELDS)
    await _check(db, scene, settings, scene.product_id)
    await _fields(db, scene, {"segment_columns": []})

    codes = {
        item.code
        for item in await review.find_attention(
            db, company_id=scene.company_id, test_id=scene.test_id
        )
    }
    assert attention.AttentionCode.ASSIGNMENTS_UNCHECKED in codes


async def test_without_assignments_the_analyst_is_warned(db: AsyncSession) -> None:
    scene = await build_scene(db)
    found = {
        item.code: item
        for item in await review.find_attention(
            db, company_id=scene.company_id, test_id=scene.test_id
        )
    }
    missing = found[attention.AttentionCode.ASSIGNMENTS_MISSING]
    assert missing.level is attention.AttentionLevel.WARNING
    assert "assignment_table" in missing.details["fields"]


async def test_no_assignments_before_launch_is_not_a_problem(
    db: AsyncSession, settings: Settings
) -> None:
    scene = await build_scene(db)
    await demo_connection(db, settings, scene.company_id)
    await _fields(db, scene, {**PG_FIELDS, "experiment_key": "not-started-yet"})

    run = await _check(db, scene, settings, scene.product_id)

    assert run.result_aggregates["findings"] == ["no_assignments"]
    codes = {
        item.code
        for item in await review.find_attention(
            db, company_id=scene.company_id, test_id=scene.test_id
        )
    }
    assert attention.AttentionCode.ASSIGNMENTS_PROBLEM not in codes


async def test_a_closed_table_is_refused_by_the_guard(db: AsyncSession, settings: Settings) -> None:
    scene = await build_scene(db)
    await demo_connection(db, settings, scene.company_id)
    await _fields(db, scene, {**PG_FIELDS, "assignment_table": "shop.users"})

    verdict = await assignments.start(
        db,
        company_id=scene.company_id,
        actor_id=scene.product_id,
        test_id=scene.test_id,
        settings=settings,
    )
    assert verdict.run.status == QueryStatus.REFUSED


async def test_who_checks_follows_who_owns_the_plan(db: AsyncSession, settings: Settings) -> None:
    scene = await build_scene(db)
    await demo_connection(db, settings, scene.company_id)
    await _fields(db, scene, PG_FIELDS)

    # На дизайне — автор, не аналитик.
    with pytest.raises(AppError):
        await assignments.start(
            db,
            company_id=scene.company_id,
            actor_id=scene.first_id,
            test_id=scene.test_id,
            settings=settings,
        )
    await db.rollback()

    await add_sql(db, scene, "select 1 as unit_id, 1 as value", verified=True)
    await submit(db, scene)
    await take(db, scene, scene.first_id)
    # На проверке — взявший, не автор и не второй аналитик.
    for outsider in (scene.product_id, scene.second_id):
        with pytest.raises(AppError):
            await assignments.start(
                db,
                company_id=scene.company_id,
                actor_id=outsider,
                test_id=scene.test_id,
                settings=settings,
            )
        await db.rollback()
    run = await _check(db, scene, settings, scene.first_id)
    assert run.result_aggregates["units"] == 2000
    assert (await latest(db, scene)).analysis["variants"] == 2


@pytest.mark.parametrize(
    ("driver", "fields"), [(Driver.POSTGRES, PG_FIELDS), (Driver.CLICKHOUSE, CH_FIELDS)]
)
async def test_the_query_runs_in_each_dialect(driver: Driver, fields: dict[str, Any]) -> None:
    """Один и тот же сборщик — и для PostgreSQL, и для ClickHouse."""
    sql, values = assignments.build_sql(fields)
    rendered = template.render(sql, driver=driver, values=values)
    adapter = pg() if driver is Driver.POSTGRES else ch()
    result = await adapter.execute(rendered.sql, ROWS, rendered.params or None)

    found = assignments.summarize(result, plan=fields)
    assert [item["variant"] for item in found["variants"]] == ["control", "variant"]
    assert found["units"] == 2000
    assert found["crossed"] == 0
    assert found["findings"] == []


async def test_another_company_does_not_see_the_check(
    api: AsyncClient, crew: Crew, db: AsyncSession, settings: Settings
) -> None:
    await demo_connection(db, settings, crew.scene.company_id)
    await _fields(db, crew.scene, PG_FIELDS)
    run = await _check(db, crew.scene, settings, crew.scene.product_id)

    await sign_in(api, crew.stranger)
    path = f"{API}/tests/{crew.scene.test_id}/assignment-checks"
    assert (await api.get(path)).status_code == 404
    assert (await api.get(f"{path}/{run.id}")).status_code == 404

    await sign_in(api, crew.product)
    listed = await api.get(path)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [str(run.id)]
    shown = listed.json()[0]
    assert shown["units"] == 2000
    assert shown["findings"] == []
    assert {item["variant"] for item in shown["variants"]} == {"control", "variant"}


async def test_a_refused_check_explains_itself_in_the_user_language(
    api: AsyncClient, crew: Crew, db: AsyncSession, settings: Settings
) -> None:
    """Экран показывает причину отказа текстом, а не кодом вроде `sql_table_not_visible`."""
    await demo_connection(db, settings, crew.scene.company_id)
    await _fields(db, crew.scene, {**PG_FIELDS, "assignment_table": "shop.users"})
    await assignments.start(
        db,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.product_id,
        test_id=crew.scene.test_id,
        settings=settings,
    )
    await db.commit()

    await sign_in(api, crew.product)
    path = f"{API}/tests/{crew.scene.test_id}/assignment-checks"
    shown = (await api.get(path, headers={"accept-language": "ru"})).json()[0]
    assert shown["status"] == "refused"
    assert shown["error_code"]
    assert shown["error_message"]
    assert shown["error_message"] != shown["error_code"]
