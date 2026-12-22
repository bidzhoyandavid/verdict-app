"""Отчёт по анализу (S12, S12b; этап 8, шаг 2b).

Контрольный набор ТЗ 17.10: числа в отчёте совпадают с AnalysisRun; отклонения
и ответы на вопросы видны с тем, кто ответил; запросы — с SQL и тем, кто
запускал; метрика с днём даёт динамику, без дня — причину; отчёт только у
готового прогона; изоляция компаний и видимость теста.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import Crew
from tests.stage_7 import conftest as stage_7
from tests.stage_7.conftest import ASSIGNMENTS, longer, stopped
from tests.stage_7.test_analysis_pipeline import PRIMARY, compute, frame, plan
from tests.stage_7.test_analysis_run import _answer, _launch, _start, _work
from verdict.config import Settings
from verdict.modules.analysis.comparisons import MetricRef, Role
from verdict.modules.analysis.domain import distribution
from verdict.modules.analysis.models import AnalysisRun, AnalysisStatus
from verdict.modules.reports import charts, explain

pytestmark = pytest.mark.stage_8

API = "/api/v1"
# Та же доля оплативших, что у этапа 7, но строкой на пользователя × день.
DAY_SQL = (
    "SELECT user_id AS unit_id, created_at::date AS day, "
    "max(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) AS value "
    "FROM shop.orders WHERE created_at >= {start} AND created_at < {end} "
    "GROUP BY user_id, created_at::date"
)


async def _done(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    run = await _work(
        db,
        await _launch(db, crew, await _start(db, crew, settings), crew.scene.product_id),
        settings,
    )
    run = await _answer(db, crew, run)
    assert run.status == AnalysisStatus.DONE, run.error_detail
    return run


@pytest.fixture
async def by_day(
    db: AsyncSession, settings: Settings, crew: Crew, monkeypatch: pytest.MonkeyPatch
) -> Crew:
    """Тест, чья главная метрика отдаёт строки по дням; период — несколько дней."""
    monkeypatch.setattr(stage_7, "METRIC_SQL", DAY_SQL)
    crew = await stopped(db, settings, crew, ASSIGNMENTS)
    await longer(db, crew, days=6)
    return crew


async def test_report_numbers_are_the_run_numbers(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _done(db, analysable, settings)
    await sign_in(api, analysable.product)

    response = await api.get(f"{analysable.url}/report")
    assert response.status_code == 200, response.text
    report = response.json()

    assert report["run_id"] == str(run.id)
    assert report["verdict"] == run.results["verdict"]
    assert report["groups"] == run.results["groups"]
    [metric] = report["metrics"]
    [source] = run.results["metrics"]
    assert metric["comparisons"] == source["comparisons"]
    assert metric["name"]
    assert metric["method"] == {
        "method": "z_test_proportions",
        "reason": "proportion",
        "correction": source["correction"],
        "correction_reason": None,
    }
    # Метрика без дня: динамики нет, и отчёт говорит почему.
    assert metric["dynamics"] == {"skipped": "no_day"}
    assert f"effect:{metric['metric_id']}" in report["charts"]
    assert f"cumulative:{metric['metric_id']}" not in report["charts"]

    checks = {item["code"]: item for item in report["checks"]}
    assert set(checks) == {"srm", "overlap", "nulls", "sample", "balance"}
    assert checks["sample"]["status"] == "warning"
    assert checks["balance"]["status"] == "unavailable"

    # Ответ на вопрос о данных — с тем, кто ответил (S11 → проверка вывода).
    [deviation] = report["data_deviations"]
    assert deviation["code"] == "undersampled"
    assert deviation["answer"] == "continue"
    assert deviation["answered_by"]["id"] == str(analysable.product.id)
    assert deviation["answered_by"]["name"] == analysable.product.name

    [query] = report["queries"]
    assert query["sql"].startswith("SELECT")
    assert "{start}" in query["sql"]
    assert query["status"] == "done"
    assert query["result_rows"] == query["facts"]["units"] == 2000
    assert query["run_by"]["id"] == str(analysable.product.id)
    assert {column["name"] for column in query["columns"]} >= {"unit_id", "variant", "value"}


async def test_a_metric_by_day_draws_the_dynamics(
    api: AsyncClient, db: AsyncSession, settings: Settings, by_day: Crew
) -> None:
    run = await _done(db, by_day, settings)
    await sign_in(api, by_day.product)
    report = (await api.get(f"{by_day.url}/report")).json()

    [metric] = report["metrics"]
    dynamics = metric["dynamics"]
    assert len(dynamics["days"]) >= 2
    assert set(dynamics["daily"]) == {"control", "variant"}
    # К последнему дню накопленный эффект — итоговый.
    last = dynamics["cumulative"]["variant"][-1]
    assert last["absolute_diff"] == pytest.approx(metric["comparisons"][0]["absolute_diff"])
    assert metric["comparisons"] == run.results["metrics"][0]["comparisons"]
    for kind in ("effect", "cumulative", "daily"):
        assert f"{kind}:{metric['metric_id']}" in report["charts"]
    # Строки по дням — не единицы: в группах по-прежнему 1000 пользователей.
    assert report["groups"] == {"control": 1000, "variant": 1000}


async def test_the_report_waits_for_a_finished_run(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await sign_in(api, analysable.product)
    assert (await api.get(f"{analysable.url}/report")).status_code == 404

    run = await _work(
        db,
        await _launch(
            db, analysable, await _start(db, analysable, settings), analysable.product.id
        ),
        settings,
    )
    assert run.status == AnalysisStatus.WAITING_ANSWER
    # Пока ждут ответа, чисел нет и в отчёте: они не должны подталкивать к ответу.
    assert (await api.get(f"{analysable.url}/report")).status_code == 404
    waiting = await api.get(f"{analysable.url}/report", params={"run_id": str(run.id)})
    assert waiting.status_code == 409
    assert waiting.json()["code"] == "report_not_ready"


async def test_roles_and_companies(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _done(db, analysable, settings)
    for user in (analysable.product, analysable.first, analysable.owner):
        await sign_in(api, user)
        assert (await api.get(f"{analysable.url}/report")).status_code == 200
    # Чужая компания и чужая команда теста не видят — и отчёта тоже.
    for user in (analysable.stranger, analysable.other_team):
        await sign_in(api, user)
        assert (await api.get(f"{analysable.url}/report")).status_code == 404
        by_id = await api.get(f"{analysable.url}/report", params={"run_id": str(run.id)})
        assert by_id.status_code == 404


# --- графики и проверки без базы -----------------------------------------------------------


def _outcome(metric_type: str = "mean") -> dict[str, Any]:
    units = frame(
        {"control": 1500, "variant": 1500},
        {"control": lambda rng, n: rng.exponential(10, n),
         "variant": lambda rng, n: rng.exponential(11, n)},
    )  # fmt: skip
    outcome, _ = compute({PRIMARY: units}, plan([MetricRef(PRIMARY, metric_type, Role.PRIMARY)]))
    results: dict[str, Any] = outcome.results
    return results


def test_the_histogram_holds_every_unit_in_shared_bins() -> None:
    [metric] = _outcome()["metrics"]
    found = metric["distribution"]
    assert len(found["edges"]) == distribution.BINS + 1
    for group in ("control", "variant"):
        total = sum(found["counts"][group]) + found["below"][group] + found["above"][group]
        assert total == 1500
    rare = {"control": lambda r, n: r.random(n) < 0.1, "variant": lambda r, n: r.random(n) < 0.1}
    proportion = frame({"control": 100, "variant": 100}, rare)
    assert (
        distribution.histogram(
            proportion.assign(value=proportion["value"].astype(int)),
            metric_type="proportion",
            groups=["control", "variant"],
        )
        is None
    )


def test_charts_are_plain_json_in_the_viewer_language() -> None:
    [metric] = _outcome()["metrics"]
    ru = charts.effect(metric, name="Выручка", locale="ru")
    en = charts.distribution(metric, name="Revenue", locale="en")
    assert ru is not None
    assert en is not None
    assert "Эффект" in ru["layout"]["title"]["text"]
    assert "Distribution" in en["layout"]["title"]["text"]
    # Нет numpy и строк: только то, что пройдёт в ответ API.
    assert json.dumps(ru)


def test_checks_mark_what_deviates() -> None:
    results = _outcome()
    results["deviations"] = [{"code": "srm", "p_value": 0.0001}]
    results["checks"]["srm"]["has_srm"] = True
    found = {item["code"]: item["status"] for item in explain.checks(results)}
    assert found["srm"] == explain.CheckStatus.WARNING
    assert found["overlap"] == explain.CheckStatus.OK
    assert found["sample"] == explain.CheckStatus.UNAVAILABLE
