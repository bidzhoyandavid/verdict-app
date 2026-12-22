"""Чат по отчёту и проверки по просьбе (S12; этап 8, шаг 3).

Контрольный набор: проверка считается тем же конвейером на свежих данных и
лежит рядом с анализом; вывод, статус теста и отчёт по-прежнему по анализу;
правку SQL и чужой тест проверка не принимает; модель видит только агрегаты.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.stage_4.conftest import sign_in
from tests.stage_4.test_golden_dialogs import replay
from tests.stage_5.test_review_api import Crew
from tests.stage_7.conftest import longer
from tests.stage_8.test_report import _done
from verdict.config import Settings
from verdict.core.errors import ConflictError
from verdict.modules.analysis import extra, service
from verdict.modules.analysis.models import AnalysisPurpose, AnalysisRun, AnalysisStatus
from verdict.modules.assistant import loop
from verdict.modules.assistant import report as assistant_report
from verdict.modules.tests import service as tests
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_8

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "report"
WINDOW = {"type": "window", "drop_first_days": 2, "instruction": "без первых двух дней"}


async def _reviewed(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    # Окну нужен период длиннее двух дней: демо-тест остановлен в день запуска.
    await longer(db, crew)
    run = await _done(db, crew, settings)
    test = await tests.get_test(db, company_id=crew.scene.company_id, test_id=crew.scene.test_id)
    assert Status(test.status) is Status.CONCLUSION_REVIEW
    return run


async def _check(
    db: AsyncSession, crew: Crew, settings: Settings, variations: list[dict[str, object]]
) -> AnalysisRun:
    run = await extra.start_check(
        db,
        settings=settings,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.product_id,
        test_id=crew.scene.test_id,
        variations=variations,
        request="А если без первых двух дней?",
    )
    await db.commit()
    return run


async def test_a_check_runs_the_plan_with_a_variation_and_leaves_the_conclusion(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    from verdict.modules.analysis import worker

    parent = await _reviewed(db, analysable, settings)
    check = await _check(db, analysable, settings, [WINDOW])
    assert check.status == AnalysisStatus.QUEUED
    assert check.purpose == AnalysisPurpose.CHECK
    assert check.parent_run_id == parent.id
    # Отклонения анализа переходят в проверку, вариация помечена своей.
    [added] = extra.variations(check)
    assert added["type"] == "window"
    assert added["drop_first_days"] == 2

    check = await worker.execute(db, run_id=check.id, settings=settings)
    await db.commit()
    assert check.status == AnalysisStatus.DONE, check.error_detail
    assert check.results["metrics"]

    test = await tests.get_test(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    assert Status(test.status) is Status.CONCLUSION_REVIEW
    # Анализ — по-прежнему последний: проверки не видны среди прогонов S11.
    runs = await service.list_runs(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    assert [run.id for run in runs] == [parent.id]
    assert (
        await extra.latest_analysis(
            db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
        )
    ).id == parent.id  # type: ignore[union-attr]


async def test_a_check_refuses_sql_edits_and_empty_requests(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    parent = await _reviewed(db, analysable, settings)
    metric_id = parent.queries[0]["metric_id"]
    with pytest.raises(ConflictError) as error:
        await _check(
            db,
            analysable,
            settings,
            [{"type": "sql_edit", "metric_id": metric_id, "sql": "SELECT 1"}],
        )
    assert error.value.code == "check_sql_edit"
    with pytest.raises(ConflictError) as error:
        await _check(db, analysable, settings, [])
    assert error.value.code == "check_empty"


async def test_checks_only_while_the_conclusion_is_in_review(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    with pytest.raises(ConflictError) as error:
        await _check(db, analysable, settings, [WINDOW])
    assert error.value.code == "check_not_in_review"


async def test_the_report_lists_checks_apart_from_the_analysis(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    from verdict.modules.analysis import worker

    parent = await _reviewed(db, analysable, settings)
    check = await _check(db, analysable, settings, [WINDOW])
    await worker.execute(db, run_id=check.id, settings=settings)
    await db.commit()
    await sign_in(api, analysable.product)

    report = (await api.get(f"{analysable.url}/report")).json()
    assert report["run_id"] == str(parent.id)
    [listed] = report["extra_checks"]
    assert listed["run_id"] == str(check.id)
    assert listed["status"] == "done"
    assert listed["request"] == "А если без первых двух дней?"
    assert listed["requested_by"]["id"] == str(analysable.product.id)
    assert [item["type"] for item in listed["variations"]] == ["window"]
    assert listed["metrics"][0]["comparisons"]
    # Отчёт проверки отдельно не строится: это часть отчёта анализа.
    response = await api.get(f"{analysable.url}/report", params={"run_id": str(check.id)})
    assert response.status_code == 404


async def test_the_agent_runs_a_check_and_calls_it_a_check(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    await _reviewed(db, analysable, settings)
    scene = analysable.scene
    [result] = await replay(
        db,
        sessions,
        scenario="check_without_first_days",
        company_id=scene.company_id,
        test_id=scene.test_id,
        author_id=scene.product_id,
        says=["А если без первых двух дней?"],
        settings=settings,
        golden=GOLDEN,
        forbidden=[str(scene.company_id), str(scene.test_id), str(scene.product_id)],
    )
    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["run_check"]
    [check] = await service.list_runs(
        db, company_id=scene.company_id, test_id=scene.test_id, purpose=AnalysisPurpose.CHECK
    )
    assert check.status == AnalysisStatus.DONE
    assert check.request == "А если без первых двух дней?"
    test = await tests.get_test(db, company_id=scene.company_id, test_id=scene.test_id)
    assert Status(test.status) is Status.CONCLUSION_REVIEW


async def test_the_agent_cannot_edit_sql_in_a_check(
    db: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    analysable: Crew,
) -> None:
    await _reviewed(db, analysable, settings)
    scene = analysable.scene
    [result] = await replay(
        db,
        sessions,
        scenario="check_cannot_edit_sql",
        company_id=scene.company_id,
        test_id=scene.test_id,
        author_id=scene.product_id,
        says=["Посчитай по другому SQL"],
        settings=settings,
        golden=GOLDEN,
    )
    assert result.outcome is loop.Outcome.ANSWERED
    assert result.tool_calls == ["run_check"]
    checks = await service.list_runs(
        db, company_id=scene.company_id, test_id=scene.test_id, purpose=AnalysisPurpose.CHECK
    )
    assert checks == []


async def test_the_prompt_state_carries_aggregates_only(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _reviewed(db, analysable, settings)
    test = await tests.get_test(
        db, company_id=analysable.scene.company_id, test_id=analysable.scene.test_id
    )
    state = await assistant_report.prompt_state(db, test=test)
    text = str(state)
    assert state["analysis"]["metrics"][0]["comparisons"]
    assert state["checks"] == []
    # Строк данных в состоянии нет: распределения и дневные ряды не уходят в модель.
    assert "distribution" not in text
    assert "'daily'" not in text
    assert str(analysable.scene.company_id) not in text
