"""SQL метрики с днём: строки «единица × день» (ADR-0006; этап 8, шаг 2).

Контрольный набор: день необязателен и узнаётся по колонкам SQL; обёртка в
хранилище сворачивает дни по единице и даёт те же агрегаты, что SQL без дней;
конвейер по дням считает то же, что по единицам, а динамика к последнему дню
совпадает с итоговым эффектом; в результат идут только числа по группе и дню.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from tests.stage_2.test_adapters import ch, pg
from tests.stage_7.test_analysis_pipeline import PRIMARY, compute, frame, metric, plan
from tests.stage_7.test_metric_contract import ROWS
from verdict.modules.analysis import data, query
from verdict.modules.analysis.comparisons import MetricRef, Role
from verdict.modules.analysis.domain import dynamics
from verdict.modules.catalog import check, contract
from verdict.modules.catalog.models import MetricType
from verdict.modules.files.models import FileFormat
from verdict.modules.warehouse.models import Driver

pytestmark = pytest.mark.stage_8

PG_DAYS = {
    MetricType.MEAN: (
        "SELECT user_id AS unit_id, created_at::date AS day, sum(amount) AS value "
        "FROM shop.orders GROUP BY user_id, created_at::date",
        "SELECT user_id AS unit_id, sum(amount) AS value FROM shop.orders GROUP BY user_id",
    ),
    MetricType.PROPORTION: (
        "SELECT user_id AS unit_id, created_at::date AS day, "
        "max(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) AS value "
        "FROM shop.orders GROUP BY user_id, created_at::date",
        "SELECT user_id AS unit_id, max(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) AS value "
        "FROM shop.orders GROUP BY user_id",
    ),
    MetricType.RATIO: (
        "SELECT user_id AS unit_id, created_at::date AS day, count(*) AS numerator, "
        "sum(amount) AS denominator FROM shop.orders GROUP BY user_id, created_at::date",
        "SELECT user_id AS unit_id, count(*) AS numerator, sum(amount) AS denominator "
        "FROM shop.orders GROUP BY user_id",
    ),
}
CH_DAYS = (
    "SELECT user_id AS unit_id, toDate(ts) AS day, toFloat64(sum(revenue)) AS value "
    "FROM shop.events GROUP BY user_id, toDate(ts)",
    "SELECT user_id AS unit_id, toFloat64(sum(revenue)) AS value FROM shop.events GROUP BY user_id",
)


# --- договор и обёртка ---------------------------------------------------------------------


def test_a_day_is_found_by_the_columns_and_is_optional() -> None:
    with_day, without = PG_DAYS[MetricType.MEAN]
    assert contract.has_day(with_day, driver=Driver.POSTGRES)
    assert not contract.has_day(without, driver=Driver.POSTGRES)
    # `*` не раскрыть: считаем, что дня нет — расчёт верен, теряется только динамика.
    assert not contract.has_day("SELECT * FROM shop.orders", driver=Driver.POSTGRES)
    contract.require_columns(with_day, metric_type=MetricType.MEAN, driver=Driver.POSTGRES)


class _Metric:
    def __init__(self, metric_type: MetricType) -> None:
        self.metric_type = metric_type


async def _aggregates(driver: Driver, sql: str, metric_type: MetricType) -> dict[str, Any]:
    adapter = pg() if driver is Driver.POSTGRES else ch()
    wrapped = contract.wrapper(metric_type)(driver)(sql)
    return check.aggregates(_Metric(metric_type), await adapter.execute(wrapped, ROWS))  # type: ignore[arg-type]


@pytest.mark.parametrize("metric_type", list(PG_DAYS))
async def test_the_wrapper_folds_days_into_units(metric_type: MetricType) -> None:
    """Агрегаты по дням = агрегаты строки на единицу: проверка и базовое значение не меняются."""
    with_day, without = PG_DAYS[metric_type]
    days = await _aggregates(Driver.POSTGRES, with_day, metric_type)
    units = await _aggregates(Driver.POSTGRES, without, metric_type)
    assert days["units"] == units["units"] == 2000
    assert days["value"] == pytest.approx(units["value"])
    assert days["std"] == pytest.approx(units["std"])


async def test_the_wrapper_folds_days_in_clickhouse() -> None:
    days = await _aggregates(Driver.CLICKHOUSE, CH_DAYS[0], MetricType.MEAN)
    units = await _aggregates(Driver.CLICKHOUSE, CH_DAYS[1], MetricType.MEAN)
    assert days["units"] == units["units"]
    assert days["value"] == pytest.approx(units["value"])
    assert days["std"] == pytest.approx(units["std"])


def test_the_analysis_query_brings_the_day_only_when_the_metric_has_it() -> None:
    assignments = {
        "assignment_table": "shop.experiment_assignment",
        "assignment_unit_column": "user_id",
        "assignment_variant_column": "variant",
    }
    sql = PG_DAYS[MetricType.MEAN][0]
    assert "m.day AS day" in query.build(assignments, metric_sql=sql, metric_type="mean", day=True)
    assert "m.day" not in query.build(assignments, metric_sql=sql, metric_type="mean")


# --- конвейер ------------------------------------------------------------------------------


def by_days(units: pd.DataFrame, *, days: int, seed: int = 3, ratio: bool = False) -> pd.DataFrame:
    """Разложить значение каждой единицы по случайным дням: сумма по дням — то же значение.

    Часть единиц — без строк метрики вовсе (пустой день и значение), как у LEFT JOIN.
    """
    rng = np.random.default_rng(seed)
    columns = ["numerator", "denominator"] if ratio else ["value"]
    calendar = pd.date_range("2026-11-01", periods=days, freq="D")
    parts = []
    for split in range(2):
        part = units.copy()
        part[query.DAY] = calendar[rng.integers(0, days, len(units))]
        for name in columns:
            share = rng.random(len(units)) if split == 0 else None
            part[name] = units[name] * share if share is not None else None
        parts.append(part)
    first, second = parts
    for name in columns:
        second[name] = units[name] - first[name]
    return pd.concat([first, second], ignore_index=True)


@pytest.mark.parametrize(
    ("metric_type", "values"),
    [
        ("mean", {"control": lambda rng, n: rng.exponential(100, n),
                  "variant": lambda rng, n: rng.exponential(104, n)}),
        ("ratio", {"control": lambda rng, n: (rng.poisson(3, n), rng.poisson(10, n) + 1),
                   "variant": lambda rng, n: (rng.poisson(3.2, n), rng.poisson(10, n) + 1)}),
    ],
)  # fmt: skip
def test_days_give_the_same_result_as_units(metric_type: str, values: dict[str, Any]) -> None:
    ratio = metric_type == "ratio"
    units = frame({"control": 3000, "variant": 3000}, values, ratio=ratio)
    metrics = [MetricRef(PRIMARY, metric_type, Role.PRIMARY)]

    plain, _ = compute({PRIMARY: units}, plan(metrics))
    daily, names = compute({PRIMARY: by_days(units, days=14, ratio=ratio)}, plan(metrics))

    assert names == ["checks", "effects", "segments", "verdict"]
    base, found = metric(plain, PRIMARY), metric(daily, PRIMARY)
    assert base["dynamics"] == {"skipped": dynamics.Skipped.NO_DAY}
    for key in ("control_mean", "treatment_mean", "absolute_diff", "ci_low", "ci_high", "p_value"):
        assert found["comparisons"][0][key] == pytest.approx(base["comparisons"][0][key])
    assert daily.results["groups"] == plain.results["groups"]

    # Накопленный эффект к последнему дню — итоговый эффект.
    curve = found["dynamics"]["cumulative"]["variant"]
    assert len(curve) == len(found["dynamics"]["days"]) == 14
    for key in ("absolute_diff", "ci_low", "ci_high"):
        assert curve[-1][key] == pytest.approx(base["comparisons"][0][key])


def test_a_proportion_converts_once_over_its_days() -> None:
    units = frame(
        {"control": 2000, "variant": 2000},
        {"control": lambda rng, n: (rng.random(n) < 0.1).astype(int),
         "variant": lambda rng, n: (rng.random(n) < 0.13).astype(int)},
    )  # fmt: skip
    # Сконвертировавшиеся — в двух днях по единице: максимум, а не сумма.
    converted = units[units["value"] == 1]
    days = pd.concat(
        [
            converted.assign(day=pd.Timestamp("2026-11-01")),
            converted.assign(day=pd.Timestamp("2026-11-03")),
            units[units["value"] == 0].assign(day=pd.Timestamp("2026-11-02")),
        ],
        ignore_index=True,
    )
    metrics = [MetricRef(PRIMARY, "proportion", Role.PRIMARY)]
    plain, _ = compute({PRIMARY: units}, plan(metrics))
    daily, _ = compute({PRIMARY: days}, plan(metrics))

    row, base = metric(daily, PRIMARY)["comparisons"][0], metric(plain, PRIMARY)["comparisons"][0]
    assert row["control_mean"] == pytest.approx(base["control_mean"])
    assert row["treatment_mean"] == pytest.approx(base["treatment_mean"])
    found = metric(daily, PRIMARY)["dynamics"]
    assert found["days"] == ["2026-11-01", "2026-11-02", "2026-11-03"]
    # В первый день сконвертировались все, кто сконвертируется; второй день без конверсий.
    assert found["daily"]["control"][0] == pytest.approx(base["control_mean"])
    assert found["daily"]["control"][1] == 0
    assert found["cumulative"]["variant"][0]["absolute_diff"] == pytest.approx(
        base["absolute_diff"]
    )


def test_daily_values_add_up_to_the_total() -> None:
    units = frame(
        {"control": 2000, "variant": 2000},
        {"control": lambda rng, n: rng.exponential(50, n),
         "variant": lambda rng, n: rng.exponential(50, n)},
    )  # fmt: skip
    outcome, _ = compute(
        {PRIMARY: by_days(units, days=7)}, plan([MetricRef(PRIMARY, "mean", Role.PRIMARY)])
    )
    found = metric(outcome, PRIMARY)
    for name, column in (("control", "control_mean"), ("variant", "treatment_mean")):
        total = sum(value for value in found["dynamics"]["daily"][name] if value is not None)
        assert total == pytest.approx(found["comparisons"][0][column])


def test_the_outlier_rule_cuts_the_curve_too() -> None:
    def revenue(rng: Any, n: int) -> Any:
        values = rng.exponential(100, n)
        values[:5] = 1_000_000
        return values

    units = frame({"control": 2000, "variant": 2000}, {"control": revenue, "variant": revenue})
    rule = [{"type": "outliers", "rule": "winsorize", "upper_q": 0.99}]
    outcome, _ = compute(
        {PRIMARY: by_days(units, days=5)},
        plan([MetricRef(PRIMARY, "mean", Role.PRIMARY)], instructions=rule),
    )
    found = metric(outcome, PRIMARY)
    last = found["dynamics"]["cumulative"]["variant"][-1]
    assert last["absolute_diff"] == pytest.approx(found["comparisons"][0]["absolute_diff"])


def test_too_many_days_leave_the_report_without_dynamics() -> None:
    units = frame(
        {"control": 500, "variant": 500},
        {"control": lambda rng, n: rng.exponential(5, n),
         "variant": lambda rng, n: rng.exponential(5, n)},
    )  # fmt: skip
    outcome, _ = compute(
        {PRIMARY: by_days(units, days=dynamics.MAX_DAYS + 30)},
        plan([MetricRef(PRIMARY, "mean", Role.PRIMARY)]),
    )
    found = metric(outcome, PRIMARY)["dynamics"]
    assert found["skipped"] == dynamics.Skipped.TOO_MANY_DAYS
    assert metric(outcome, PRIMARY)["comparisons"][0]["absolute_diff"] is not None


def test_dynamics_hold_only_numbers_by_group_and_day() -> None:
    units = frame(
        {"control": 1000, "variant": 1000},
        {"control": lambda rng, n: rng.exponential(5, n),
         "variant": lambda rng, n: rng.exponential(5, n)},
    )  # fmt: skip
    outcome, _ = compute(
        {PRIMARY: by_days(units, days=3)}, plan([MetricRef(PRIMARY, "mean", Role.PRIMARY)])
    )
    found = metric(outcome, PRIMARY)["dynamics"]
    assert set(found) == {"days", "daily", "cumulative", "ci_level"}
    assert set(found["daily"]) == {"control", "variant"}
    assert all(len(series) == 3 for series in found["daily"].values())


def test_a_timestamp_day_is_cut_to_its_own_date() -> None:
    """Время вместо даты — день в поясе, который дал SQL, без перевода в UTC."""
    values = pd.Series(pd.to_datetime(["2026-11-01 23:30"]).tz_localize("Asia/Dubai"))
    assert dynamics._as_day(values).iloc[0] == pd.Timestamp("2026-11-01")


# --- файл ----------------------------------------------------------------------------------


def test_a_file_with_days_reads_like_the_warehouse(tmp_path: Path) -> None:
    units = frame(
        {"control": 800, "variant": 800},
        {"control": lambda rng, n: rng.exponential(5, n),
         "variant": lambda rng, n: rng.exponential(6, n)},
    )  # fmt: skip
    rows = by_days(units, days=4)
    path = tmp_path / "export.csv"
    rows.rename(columns={"unit_id": "user", "variant": "group", "value": "paid", "day": "date"})[
        ["user", "group", "date", "paid"]
    ].to_csv(path, index=False)
    metrics = [{"metric_id": PRIMARY, "metric_type": "mean"}]
    mapping = {"unit_id": "user", "variant": "group", "day": "date",
               "metrics": {PRIMARY: {"value": "paid"}}}  # fmt: skip

    frames = data.from_file(
        path, file_format=FileFormat.CSV, column_map=mapping, metrics=metrics, segments=[]
    )
    from_file, _ = compute(frames, plan([MetricRef(PRIMARY, "mean", Role.PRIMARY)]))
    from_rows, _ = compute({PRIMARY: rows}, plan([MetricRef(PRIMARY, "mean", Role.PRIMARY)]))

    assert metric(from_file, PRIMARY)["comparisons"][0]["absolute_diff"] == pytest.approx(
        metric(from_rows, PRIMARY)["comparisons"][0]["absolute_diff"]
    )
    assert (
        metric(from_file, PRIMARY)["dynamics"]["days"]
        == metric(from_rows, PRIMARY)["dynamics"]["days"]
    )
