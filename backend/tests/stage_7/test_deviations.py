"""Инструкции → отклонения от плана (этап 7, шаг 6; правило 15.5).

Контрольный набор: список типов закрыт кодом; отклонение проверяется против
плана; влияние на мощность считает код; отклонения над запросом пересобирают
SQL прогона; без подтверждения подписавшего прогон не выполняется, а сам он
получает письмо; готовый анализ уходит на проверку вывода с письмом
одобряющим; ассистент на анализе пишет только отклонения; чужая компания
прогона не видит.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import csrf
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import Crew
from tests.stage_5.test_review_letters import sent_to
from tests.stage_6.test_launch import load
from tests.stage_7.conftest import METRIC_SQL
from verdict.config import Settings
from verdict.core.errors import AppError, ConflictError
from verdict.modules.analysis import deviations, service, worker
from verdict.modules.analysis.models import AnalysisRun, AnalysisSource, AnalysisStatus
from verdict.modules.assistant import analysis as assistant_analysis
from verdict.modules.assistant import service as assistant
from verdict.modules.assistant.tools import ToolCallContext
from verdict.modules.notify.models import NotificationKind
from verdict.modules.tests.models import TestStatus as Status
from verdict.modules.warehouse import runner

pytestmark = pytest.mark.stage_7

API = "/api/v1"
PERIOD = (datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 15, tzinfo=UTC))
PLAN = {"segment_columns": ["country"]}
METRIC_ID = str(uuid.uuid4())
ANALYSIS = {"metrics": [{"metric_id": METRIC_ID, "role": "primary", "metric_type": "proportion"}]}


def _check(items: list[dict[str, Any]], *, from_file: bool = False, **more: Any) -> None:
    deviations.check(
        deviations.parse(items),
        plan=more.get("plan", PLAN),
        analysis=ANALYSIS,
        from_file=from_file,
        file_segments=more.get("file_segments"),
        period=PERIOD,
    )


# --- закрытый список --------------------------------------------------------------------


@pytest.mark.parametrize(
    "item",
    [
        {"type": "change_method", "method": "mann_whitney"},
        {"type": "window", "drop_first_days": 1, "verdict": "ship"},
        {"type": "outliers", "upper_q": 0.5},
        {"type": "add_segment", "column": "country; DROP TABLE x"},
        {"type": "exclude_segment_values", "segment": "country", "values": []},
    ],
)
def test_only_the_closed_list_is_a_deviation(item: dict[str, Any]) -> None:
    with pytest.raises(ConflictError) as failure:
        deviations.parse([item])
    assert failure.value.code == "deviation_invalid"


@pytest.mark.parametrize(
    ("items", "code", "more"),
    [
        (
            [{"type": "window", "drop_first_days": 10, "drop_last_days": 4}],
            "deviation_window_empty",
            {},
        ),
        ([{"type": "window"}], "deviation_invalid", {}),
        (
            [{"type": "window", "drop_first_days": 1}, {"type": "window", "drop_last_days": 1}],
            "deviation_duplicate",
            {},
        ),
        (
            [{"type": "exclude_segment_values", "segment": "platform", "values": ["ios"]}],
            "deviation_unknown_segment",
            {},
        ),
        ([{"type": "add_segment", "column": "country"}], "deviation_segment_exists", {}),
        (
            [{"type": "outliers", "metric_id": str(uuid.uuid4())}],
            "deviation_unknown_metric",
            {},
        ),
        (
            [{"type": "window", "drop_first_days": 1}],
            "deviation_needs_warehouse",
            {"from_file": True},
        ),
        (
            [{"type": "add_segment", "column": "platform"}],
            "deviation_segment_not_mapped",
            {"from_file": True, "file_segments": {"country": "geo"}},
        ),
    ],
)
def test_a_deviation_must_fit_the_plan(
    items: list[dict[str, Any]], code: str, more: dict[str, Any]
) -> None:
    with pytest.raises(ConflictError) as failure:
        _check(items, **more)
    assert failure.value.code == code


def test_an_added_segment_can_be_narrowed_right_away() -> None:
    _check(
        [
            {"type": "add_segment", "column": "platform"},
            {"type": "exclude_segment_values", "segment": "platform", "values": ["ios"]},
        ]
    )
    found = deviations.parse([{"type": "add_segment", "column": "platform"}])
    assert deviations.segments(PLAN, found) == ["country", "platform"]


def test_a_narrow_window_costs_power() -> None:
    """Меньше дней — меньше единиц: ловится только больший эффект. Считает код."""
    estimate = {
        "metric_type": "proportion",
        "baseline": 0.1,
        "units_per_day": 1000,
        "mde_relative": 0.1,
        "shares": [0.5, 0.5],
        "alpha": 0.05,
        "power": 0.8,
    }
    [item] = deviations.parse([{"type": "window", "drop_first_days": 7}])
    found = deviations.impact(item, period=PERIOD, estimate=estimate)
    assert found["days_before"] == 14
    assert found["days_after"] == 7
    assert found["sample_share"] == 0.5
    assert found["mde_relative_after"] > found["mde_relative_before"]


def test_stored_deviations_skip_what_code_no_longer_knows() -> None:
    found = deviations.stored(
        [
            {"type": "outliers", "upper_q": 0.99, "impact": {"kind": "same_sample"}},
            {"type": "something_old"},
        ]
    )
    assert [item.type for item in found] == ["outliers"]


# --- прогон -------------------------------------------------------------------------------


async def _longer(db: AsyncSession, crew: Crew, days: int = 10) -> None:
    """Демо-тест остановлен в день запуска; окну нужен период длиннее суток."""
    test = await load(db, crew.scene)
    test.started_on = (datetime.now(UTC) - timedelta(days=days)).date()
    await db.commit()


async def _draft(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    run = await service.start(
        db,
        settings=settings,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.product_id,
        test_id=crew.scene.test_id,
        source=AnalysisSource.WAREHOUSE,
    )
    await db.commit()
    return run


async def _set(
    db: AsyncSession, crew: Crew, settings: Settings, run: AnalysisRun, items: list[dict[str, Any]]
) -> AnalysisRun:
    found = await service.set_deviations(
        db,
        settings=settings,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.product_id,
        test_id=crew.scene.test_id,
        run_id=run.id,
        items=items,
    )
    await db.commit()
    return found


async def _query(db: AsyncSession, run: AnalysisRun) -> Any:
    return await runner.get_run(
        db, company_id=run.company_id, run_id=uuid.UUID(run.queries[0]["query_run_id"])
    )


async def test_query_deviations_rebuild_the_sql(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _longer(db, analysable)
    run = await _draft(db, analysable, settings)
    before = await _query(db, run)

    run = await _set(
        db,
        analysable,
        settings,
        run,
        [
            {"type": "window", "drop_first_days": 2, "instruction": "без первых двух дней"},
            {"type": "add_segment", "column": "experiment"},
        ],
    )

    after = await _query(db, run)
    assert after.id != before.id
    assert "segment_0" in after.sql_template
    assert "segment_0" not in before.sql_template
    shifted = datetime.fromisoformat(after.params["start"]) - datetime.fromisoformat(
        before.params["start"]
    )
    assert shifted == timedelta(days=2)
    window = run.deviations[0]
    assert window["instruction"] == "без первых двух дней"
    assert window["impact"]["days_before"] - window["impact"]["days_after"] == 2


async def test_an_sql_edit_keeps_the_metric_contract(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _draft(db, analysable, settings)
    run_id, metric_id = run.id, run.queries[0]["metric_id"]

    with pytest.raises(ConflictError) as failure:
        await _set(
            db,
            analysable,
            settings,
            run,
            [{"type": "sql_edit", "metric_id": metric_id, "sql": "SELECT 1 AS total"}],
        )
    assert failure.value.code == "metric_sql_contract"
    await db.rollback()
    run = await service.get_run(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id, run_id=run_id
    )

    edited = METRIC_SQL.replace("'paid'", "'delivered'")
    run = await _set(
        db, analysable, settings, run, [{"type": "sql_edit", "metric_id": metric_id, "sql": edited}]
    )
    assert run.deviations[0]["sql_before"] == METRIC_SQL
    assert run.queries[0]["sql_edited"] is True
    assert "'delivered'" in (await _query(db, run)).sql_template


async def test_deviations_are_set_only_on_a_draft(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _draft(db, analysable, settings)
    run = await _set(db, analysable, settings, run, [{"type": "outliers"}])
    await service.launch(
        db,
        company_id=run.company_id,
        actor_id=analysable.scene.product_id,
        test_id=run.test_id,
        run_id=run.id,
    )
    await db.commit()

    with pytest.raises(ConflictError) as failure:
        await _set(db, analysable, settings, run, [])
    assert failure.value.code == "analysis_not_draft"


async def test_the_signer_is_asked_by_letter_and_alone_can_run_it(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run = await _draft(db, analysable, settings)
    run = await _set(db, analysable, settings, run, [{"type": "outliers", "upper_q": 0.95}])
    run = await service.launch(
        db, company_id=run.company_id, actor_id=scene.product_id, test_id=run.test_id, run_id=run.id
    )
    await db.commit()

    assert run.status == AnalysisStatus.AWAITING_CONFIRMATION
    # Подписал план первый аналитик: письмо ему, а не всему пулу.
    assert await sent_to(db, scene, NotificationKind.ANALYSIS_CONFIRMATION_NEEDED) == {
        scene.first_id
    }
    with pytest.raises(AppError) as failure:
        await service.confirm(
            db,
            company_id=run.company_id,
            actor_id=scene.second_id,
            test_id=run.test_id,
            run_id=run.id,
        )
    assert failure.value.code == "analysis_not_signer"


async def test_a_finished_analysis_goes_to_conclusion_review(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run = await _draft(db, analysable, settings)
    run = await service.launch(
        db, company_id=run.company_id, actor_id=scene.product_id, test_id=run.test_id, run_id=run.id
    )
    await db.commit()
    run = await worker.execute(db, run_id=run.id, settings=settings)
    await db.commit()
    # Демо-тест не добран: вопрос «недобор» — сначала ответ человека.
    assert run.status == AnalysisStatus.WAITING_ANSWER
    assert (await load(db, scene)).status == Status.ANALYSIS

    run = await service.answer(
        db,
        company_id=run.company_id,
        actor_id=scene.product_id,
        test_id=run.test_id,
        run_id=run.id,
        answers={question["id"]: "continue" for question in run.questions},
    )
    await db.commit()

    assert run.status == AnalysisStatus.DONE
    assert (await load(db, scene)).status == Status.CONCLUSION_REVIEW
    # Одобряющим команды, автор вывод не одобряет.
    assert await sent_to(db, scene, NotificationKind.CONCLUSION_REVIEW_NEEDED) == {
        scene.first_id,
        scene.second_id,
    }


async def test_a_window_runs_end_to_end(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    """Подтверждённое окно доходит до данных: запрос с суженным периодом выполняется."""
    scene = analysable.scene
    await _longer(db, analysable)
    run = await _draft(db, analysable, settings)
    run = await _set(db, analysable, settings, run, [{"type": "window", "drop_last_days": 1}])
    run = await service.launch(
        db, company_id=run.company_id, actor_id=scene.product_id, test_id=run.test_id, run_id=run.id
    )
    run = await service.confirm(
        db, company_id=run.company_id, actor_id=scene.first_id, test_id=run.test_id, run_id=run.id
    )
    await db.commit()
    run = await worker.execute(db, run_id=run.id, settings=settings)
    await db.commit()

    assert run.status in {AnalysisStatus.WAITING_ANSWER, AnalysisStatus.DONE}, run.error_detail
    assert run.steps[0]["name"] == "data"
    assert run.confirmed_by == scene.first_id


# --- ассистент ------------------------------------------------------------------------------


async def test_in_analysis_the_assistant_only_writes_deviations(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run = await _draft(db, analysable, settings)
    test = await load(db, scene)

    toolbox = assistant.build_toolbox(test, settings=settings)
    assert {spec.name for spec in toolbox.specs} == {"get_schema", "set_analysis_deviations"}
    system = await assistant.build_prompt(db, test=test, locale="ru")
    assert "set_analysis_deviations" in system
    assert "comparison_plan" in system

    context = ToolCallContext(
        company_id=scene.company_id, test_id=scene.test_id, actor_id=scene.product_id
    )
    refused = json.loads(
        await assistant_analysis.set_analysis_deviations(
            db, context, {"deviations": [{"type": "change_method"}]}, settings=settings
        )
    )
    assert refused["refused"] == "deviation_invalid"

    saved = json.loads(
        await assistant_analysis.set_analysis_deviations(
            db,
            context,
            {
                "deviations": [
                    {"type": "outliers", "upper_q": 0.99, "instruction": "обрежь выбросы"}
                ]
            },
            settings=settings,
        )
    )
    assert [item["type"] for item in saved["saved"]] == ["outliers"]
    await db.commit()
    run = await service.get_run(
        db, company_id=scene.company_id, test_id=scene.test_id, run_id=run.id
    )
    # Записано, но не запущено: запуск — человек, подтверждение — подписавший.
    assert run.status == AnalysisStatus.DRAFT
    assert run.deviations[0]["instruction"] == "обрежь выбросы"


# --- API ----------------------------------------------------------------------------------


async def test_deviations_api_and_company_isolation(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run = await _draft(db, analysable, settings)
    path = f"{API}/tests/{scene.test_id}/analysis/{run.id}/deviations"
    body = {"deviations": [{"type": "outliers", "upper_q": 0.99}]}

    await sign_in(api, analysable.stranger)
    assert (await api.put(path, json=body, headers=csrf(api))).status_code == 404

    await sign_in(api, analysable.product)
    bad = await api.put(path, json={"deviations": [{"type": "nope"}]}, headers=csrf(api))
    assert bad.status_code == 409
    assert bad.json()["code"] == "deviation_invalid"

    saved = await api.put(path, json=body, headers=csrf(api))
    assert saved.status_code == 200, saved.text
    shown = saved.json()
    assert shown["status"] == "draft"
    assert shown["deviations"][0]["impact"] == {"kind": "same_sample"}
    # Продакт задаёт отклонения, но подтверждать их не может.
    assert shown["can_confirm"] is False
    # Текст ошибки — рядом с кодом, на языке вошедшего; ошибок нет — пусто.
    assert shown["error_message"] == ""
    assert shown["metrics"][0]["query"]["error_message"] == ""
