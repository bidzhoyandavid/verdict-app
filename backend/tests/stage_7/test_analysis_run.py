"""Прогон анализа: начало, запуск, подтверждение, данные (этап 7, шаг 4).

Контрольный набор: анализ начинают только у остановленного теста и только один
за раз; запросы «назначения × метрика» собирает код и они идут обычным путём
(guard, оценка, лимит, журнал); строго по плану запускает и продакт, с
отклонениями — только аналитик, подписавший план (15.5); дорогой запрос ждёт
человека (15.1); строки анализа ограничены своим лимитом, обрезанный ответ —
отказ; файл приводится к тому же виду, что ответ хранилища; чужая компания
ничего не видит.
"""

from __future__ import annotations

import io
import uuid
from typing import Any

import pandas as pd
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import csrf
from tests.stage_2.test_adapters import ch, pg
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import Crew
from tests.stage_6.test_launch import load
from tests.stage_7.conftest import ASSIGNMENTS, METRIC_SQL, stopped
from verdict.config import Settings
from verdict.core.errors import AppError, ConflictError
from verdict.modules.analysis import query, service, worker
from verdict.modules.analysis.models import AnalysisRun, AnalysisSource, AnalysisStatus
from verdict.modules.tests import service as tests
from verdict.modules.tests import transitions
from verdict.modules.tests.models import TestStatus as Status
from verdict.modules.warehouse import runner, template
from verdict.modules.warehouse import service as warehouse
from verdict.modules.warehouse.adapters import Limits
from verdict.modules.warehouse.models import Driver, QuerySource, QueryStatus

pytestmark = pytest.mark.stage_7

API = "/api/v1"
ROWS = Limits(timeout_seconds=10, max_result_rows=10_000)


# --- сборщик запроса ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("driver", "plan", "metric_sql"),
    [
        (Driver.POSTGRES, ASSIGNMENTS, METRIC_SQL),
        (
            Driver.CLICKHOUSE,
            {
                **ASSIGNMENTS,
                "assignment_table": "shop.events",
                "assignment_time_column": "ts",
                "segment_columns": ["name"],
            },
            "SELECT user_id AS unit_id, countIf(name = 'purchase') > 0 AS value "
            "FROM shop.events WHERE ts >= {start} AND ts < {end} GROUP BY user_id",
        ),
    ],
)
async def test_assignments_times_metric_gives_a_row_per_unit(
    driver: Driver, plan: dict[str, Any], metric_sql: str
) -> None:
    sql = query.build(plan, metric_sql=metric_sql, metric_type="proportion")
    end = pd.Timestamp.now(tz="UTC").to_pydatetime()
    start = end - pd.Timedelta(days=30).to_pytimedelta()
    values = {"start": start, "end": end, "experiment": "checkout-2026"}
    rendered = template.render(sql, driver=driver, values=values)
    adapter = pg() if driver is Driver.POSTGRES else ch()

    result = await adapter.execute(rendered.sql, ROWS, rendered.params or None)
    frame = pd.DataFrame.from_records(
        list(result.rows), columns=[name.lower() for name in result.columns]
    )

    assert len(frame) == 2000
    assert frame[query.UNIT].is_unique
    assert frame[query.VARIANT].value_counts().to_dict() == {"control": 1000, "variant": 1000}
    assert (frame[query.SEEN] == 1).all()
    assert set(frame["value"].dropna().astype(int).unique()) <= {0, 1}


def test_units_without_metric_events_stay_in_the_sample() -> None:
    """LEFT JOIN: единица без событий метрики не выпадает из группы."""
    sql = query.build(ASSIGNMENTS, metric_sql=METRIC_SQL, metric_type="proportion")
    assert "LEFT JOIN" in sql
    assert "{experiment}" in sql
    assert "checkout-2026" not in sql


def test_ratio_brings_both_parts() -> None:
    sql = query.build(ASSIGNMENTS, metric_sql="SELECT 1", metric_type="ratio")
    assert "m.numerator AS numerator" in sql
    assert "m.denominator AS denominator" in sql


# --- начало и запуск ---------------------------------------------------------------------


async def _start(
    db: AsyncSession,
    crew: Crew,
    settings: Settings,
    actor_id: uuid.UUID | None = None,
    **extra: Any,
) -> AnalysisRun:
    run = await service.start(
        db,
        settings=settings,
        company_id=crew.scene.company_id,
        actor_id=actor_id or crew.scene.product_id,
        test_id=crew.scene.test_id,
        source=extra.pop("source", AnalysisSource.WAREHOUSE),
        **extra,
    )
    await db.commit()
    return run


async def _launch(
    db: AsyncSession, crew: Crew, run: AnalysisRun, actor_id: uuid.UUID
) -> AnalysisRun:
    launched = await service.launch(
        db,
        company_id=crew.scene.company_id,
        actor_id=actor_id,
        test_id=crew.scene.test_id,
        run_id=run.id,
    )
    await db.commit()
    return launched


async def _work(db: AsyncSession, run: AnalysisRun, settings: Settings) -> AnalysisRun:
    done = await worker.execute(db, run_id=run.id, settings=settings)
    await db.commit()
    return done


async def _answer(
    db: AsyncSession, crew: Crew, run: AnalysisRun, value: str = "continue"
) -> AnalysisRun:
    answered = await service.answer(
        db,
        company_id=crew.scene.company_id,
        actor_id=crew.scene.product_id,
        test_id=crew.scene.test_id,
        run_id=run.id,
        answers={question["id"]: value for question in run.questions},
    )
    await db.commit()
    return answered


async def test_the_product_runs_the_analysis_strictly_by_plan(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _start(db, analysable, settings)

    assert (await load(db, analysable.scene)).status == Status.ANALYSIS
    assert run.status == AnalysisStatus.DRAFT
    [metric] = run.queries
    assert metric["role"] == "primary"
    query_run = await runner.get_run(
        db, company_id=run.company_id, run_id=uuid.UUID(metric["query_run_id"])
    )
    assert query_run.source == QuerySource.ANALYSIS
    assert query_run.status == QueryStatus.ESTIMATED
    assert "shop.experiment_assignment" in query_run.sql_template

    run = await _launch(db, analysable, run, analysable.scene.product_id)
    assert run.status == AnalysisStatus.QUEUED
    run = await _work(db, run, settings)

    # Демо-тест остановлен в день запуска: выборка не добрана — это вопрос,
    # а не молчаливый вывод «эффекта нет».
    assert run.status == AnalysisStatus.WAITING_ANSWER, run.error_detail
    assert [question["code"] for question in run.questions] == ["undersampled"]
    assert [step["name"] for step in run.steps] == [
        "data",
        "checks",
        "effects",
        "segments",
        "verdict",
    ]
    step = run.steps[0]
    details = step["details"][metric["metric_id"]]
    assert details["units"] == 2000
    assert details["variants"] == {"control": 1000, "variant": 1000}
    assert details["units_in_several_variants"] == 0
    # Строки в журнал не попали: только их число.
    query_run = await runner.get_run(db, company_id=run.company_id, run_id=query_run.id)
    assert query_run.result_rows == 2000

    run = await _answer(db, analysable, run)
    assert run.status == AnalysisStatus.DONE
    assert run.results["verdict"]["code"] == "inconclusive"
    assert run.results["verdict"]["caveats"] == ["stopped_early", "undersampled"]
    assert run.results["metrics"][0]["method"] == "z_test_proportions"


async def test_one_live_analysis_at_a_time(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    await _start(db, analysable, settings)
    with pytest.raises(ConflictError) as failure:
        await _start(db, analysable, settings)
    assert failure.value.code == "analysis_in_progress"


async def test_a_cancelled_draft_frees_the_test(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _start(db, analysable, settings)
    await service.cancel(
        db,
        company_id=run.company_id,
        actor_id=analysable.scene.product_id,
        test_id=run.test_id,
        run_id=run.id,
    )
    await db.commit()
    again = await _start(db, analysable, settings)
    assert again.id != run.id


async def test_a_running_test_is_not_analysed(
    db: AsyncSession, settings: Settings, crew: Crew
) -> None:
    with pytest.raises(ConflictError) as failure:
        await _start(db, crew, settings)
    assert failure.value.code == "analysis_not_due"


async def test_warehouse_analysis_needs_assignments(
    db: AsyncSession, settings: Settings, crew: Crew
) -> None:
    await stopped(db, settings, crew, {})
    with pytest.raises(ConflictError) as failure:
        await _start(db, crew, settings)
    assert failure.value.code == "analysis_needs_assignments"


async def test_deviations_wait_for_the_analyst_who_signed_the_plan(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    run = await _start(db, analysable, settings)
    # Здесь важен только факт отклонения; как оно задаётся — test_deviations.py.
    run.deviations = [{"type": "outliers", "upper_q": 0.99}]
    await db.commit()

    run = await _launch(db, analysable, run, scene.product_id)
    assert run.status == AnalysisStatus.AWAITING_CONFIRMATION
    run_id = run.id

    for outsider in (scene.product_id, scene.second_id):
        with pytest.raises(AppError) as failure:
            await service.confirm(
                db,
                company_id=scene.company_id,
                actor_id=outsider,
                test_id=scene.test_id,
                run_id=run_id,
            )
        assert failure.value.code == "analysis_not_signer"
        await db.rollback()

    run = await service.confirm(
        db,
        company_id=scene.company_id,
        actor_id=scene.first_id,
        test_id=scene.test_id,
        run_id=run_id,
    )
    await db.commit()
    assert run.status == AnalysisStatus.QUEUED
    assert run.confirmed_by == scene.first_id


async def test_an_expensive_query_waits_for_a_person(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    limits = await warehouse.limits(db, analysable.scene.company_id)
    limits.max_scanned_rows = 1
    await db.commit()
    run = await _start(db, analysable, settings)
    run_id = run.id

    with pytest.raises(ConflictError) as failure:
        await _launch(db, analysable, run, analysable.scene.product_id)
    assert failure.value.code == "analysis_needs_cost_confirmation"
    await db.rollback()
    run = await service.get_run_any_company(db, run_id=run_id)

    await runner.confirm(
        db,
        company_id=run.company_id,
        confirmed_by=analysable.scene.first_id,
        run_id=uuid.UUID(run.queries[0]["query_run_id"]),
    )
    await db.commit()
    run = await _launch(db, analysable, run, analysable.scene.product_id)
    assert run.status == AnalysisStatus.QUEUED


async def test_analysis_has_its_own_row_limit(
    db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    """Лимит строк обычного запроса анализу не мешает; свой лимит — обрезка и отказ."""
    limits = await warehouse.limits(db, analysable.scene.company_id)
    limits.max_result_rows = 5
    await db.commit()
    run = await _work(
        db,
        await _launch(
            db, analysable, await _start(db, analysable, settings), analysable.scene.product_id
        ),
        settings,
    )
    assert run.status == AnalysisStatus.WAITING_ANSWER
    await _answer(db, analysable, run, "stop")

    # Прогон закрыт — следующий можно начинать.
    limits.max_analysis_rows = 100
    await db.commit()
    run = await _work(
        db,
        await _launch(
            db, analysable, await _start(db, analysable, settings), analysable.scene.product_id
        ),
        settings,
    )
    assert run.status == AnalysisStatus.FAILED
    assert run.error_code == "analysis_rows_limit"
    assert run.steps[0]["status"] == "failed"


# --- файл --------------------------------------------------------------------------------


async def _warehouse_rows(db: AsyncSession, run: AnalysisRun) -> pd.DataFrame:
    """Те же строки, что получил прогон из хранилища, — для файла-двойника."""
    query_run = await runner.get_run(
        db, company_id=run.company_id, run_id=uuid.UUID(run.queries[0]["query_run_id"])
    )
    result = await pg().execute(query_run.sql, ROWS, template.decode(query_run.params) or None)
    return pd.DataFrame.from_records(list(result.rows), columns=list(result.columns))


async def test_a_file_gives_the_same_data_as_the_warehouse(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    scene = analysable.scene
    first = await _work(
        db,
        await _launch(db, analysable, await _start(db, analysable, settings), scene.product_id),
        settings,
    )
    first = await _answer(db, analysable, first)
    rows = await _warehouse_rows(db, first)
    # Готовый анализ ушёл на проверку вывода; второй прогон — только после возврата
    # вывода (экран возврата — этап 8, здесь — тем же переходом).
    test = await tests.lock_test(db, company_id=scene.company_id, test_id=scene.test_id)
    assert test.status == Status.CONCLUSION_REVIEW
    await transitions.move(
        db, test=test, target=Status.CONCLUSION_RETURNED, actor_id=scene.first_id
    )
    await db.commit()
    # Файл называет колонки по-своему: сопоставление говорит, где что.
    upload = rows.rename(columns={"unit_id": "user", "variant": "group", "value": "paid"})[
        ["user", "group", "paid"]
    ]
    buffer = io.BytesIO()
    upload.to_csv(buffer, index=False)

    await sign_in(api, analysable.product)
    base = f"{API}/tests/{scene.test_id}"
    uploaded = await api.post(
        f"{base}/datasets",
        files={"file": ("export.csv", buffer.getvalue(), "text/csv")},
        headers=csrf(api),
    )
    assert uploaded.status_code == 201, uploaded.text
    dataset = uploaded.json()
    assert dataset["rows"] == 2000
    assert [column["name"] for column in dataset["columns"]] == ["user", "group", "paid"]

    metric_id = first.queries[0]["metric_id"]
    mapped = await api.put(
        f"{base}/datasets/{dataset['id']}/mapping",
        json={"unit_id": "user", "variant": "group", "metrics": {metric_id: {"value": "paid"}}},
        headers=csrf(api),
    )
    assert mapped.status_code == 200, mapped.text

    started = await api.post(
        f"{base}/analysis", json={"source": "file", "dataset_id": dataset["id"]}, headers=csrf(api)
    )
    assert started.status_code == 201, started.text
    launched = await api.post(f"{base}/analysis/{started.json()['id']}/launch", headers=csrf(api))
    assert launched.json()["status"] == "queued"

    second = await _work(
        db, await service.get_run_any_company(db, run_id=uuid.UUID(started.json()["id"])), settings
    )
    assert second.status == AnalysisStatus.WAITING_ANSWER, second.error_detail
    run_url = f"{base}/analysis/{second.id}"
    waiting = (await api.get(run_url)).json()
    # Пока ждут ответа, числа закрыты: они не должны подталкивать к ответу.
    assert waiting["results"] == {}
    assert [question["code"] for question in waiting["questions"]] == ["undersampled"]

    wrong = await api.post(
        f"{run_url}/answers", json={"answers": {"undersampled": "maybe"}}, headers=csrf(api)
    )
    assert wrong.status_code == 409
    assert wrong.json()["code"] == "analysis_answer_invalid"
    answered = await api.post(
        f"{run_url}/answers", json={"answers": {"undersampled": "continue"}}, headers=csrf(api)
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] == "done"
    assert answered.json()["questions"][0]["answered_by"] == str(analysable.product.id)

    # Хранилище = файл: тот же ход и те же числа до последнего знака.
    second = await service.get_run_any_company(db, run_id=second.id)
    await db.refresh(second)
    assert [step["details"] for step in second.steps] == [step["details"] for step in first.steps]
    assert second.results == first.results


@pytest.mark.parametrize(
    ("mapping", "problem"),
    [
        ({"unit_id": "user", "variant": "group"}, "primary metric: missing"),
        ({"unit_id": "nobody", "variant": "group"}, "unit_id: no column nobody"),
    ],
)
async def test_a_mapping_outside_the_file_or_plan_is_refused(
    api: AsyncClient, analysable: Crew, mapping: dict[str, Any], problem: str
) -> None:
    await sign_in(api, analysable.product)
    base = f"{API}/tests/{analysable.scene.test_id}"
    uploaded = await api.post(
        f"{base}/datasets",
        files={"file": ("export.csv", b"user,group,paid\n1,control,1\n", "text/csv")},
        headers=csrf(api),
    )
    response = await api.put(
        f"{base}/datasets/{uploaded.json()['id']}/mapping", json=mapping, headers=csrf(api)
    )
    assert response.status_code == 409
    assert response.json()["code"] == "file_mapping_invalid"
    assert problem in response.json()["details"]["problems"]


async def test_only_csv_and_parquet_are_taken(api: AsyncClient, analysable: Crew) -> None:
    await sign_in(api, analysable.product)
    response = await api.post(
        f"{API}/tests/{analysable.scene.test_id}/datasets",
        files={"file": ("export.xlsx", b"PK", "application/octet-stream")},
        headers=csrf(api),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "file_format_unsupported"


async def test_parquet_is_read_like_csv(
    api: AsyncClient, analysable: Crew, settings: Settings
) -> None:
    buffer = io.BytesIO()
    pd.DataFrame({"user": [1, 2], "group": ["control", "variant"], "paid": [1, 0]}).to_parquet(
        buffer
    )
    await sign_in(api, analysable.product)
    uploaded = await api.post(
        f"{API}/tests/{analysable.scene.test_id}/datasets",
        files={"file": ("export.parquet", buffer.getvalue(), "application/octet-stream")},
        headers=csrf(api),
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["rows"] == 2
    assert {column["name"]: column["dtype"] for column in uploaded.json()["columns"]} == {
        "user": "number",
        "group": "text",
        "paid": "number",
    }


# --- права и изоляция --------------------------------------------------------------------


async def test_roles_and_companies(api: AsyncClient, analysable: Crew) -> None:
    base = f"{API}/tests/{analysable.scene.test_id}"
    await sign_in(api, analysable.stranger)
    assert (await api.get(f"{base}/analysis")).status_code == 404
    assert (
        await api.post(f"{base}/analysis", json={"source": "warehouse"}, headers=csrf(api))
    ).status_code == 404

    await sign_in(api, analysable.product)
    started = await api.post(f"{base}/analysis", json={"source": "warehouse"}, headers=csrf(api))
    assert started.status_code == 201, started.text
    body = started.json()
    assert body["can_confirm"] is False
    assert body["metrics"][0]["query"]["sql"].startswith("SELECT")
    # Подтверждать отклонения продакту нельзя по роли (раздел 16).
    confirm = await api.post(f"{base}/analysis/{body['id']}/confirm", headers=csrf(api))
    assert confirm.status_code == 403

    await sign_in(api, analysable.stranger)
    assert (await api.get(f"{base}/analysis/{body['id']}")).status_code == 404
    answers = await api.post(
        f"{base}/analysis/{body['id']}/answers",
        json={"answers": {"srm": "continue"}},
        headers=csrf(api),
    )
    assert answers.status_code == 404
