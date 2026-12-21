"""Конвейер расчёта по плану на эталонных наборах (этап 7, шаг 5).

Контрольный набор ТЗ 17.9: эффект есть, эффекта нет, SRM, недобор выборки,
выбросы — с известным ответом. Числа сверяются с независимым расчётом
(формулы на numpy/scipy, не через `abex`), метод в результате — метод плана.
Наборы синтетические, с зафиксированным seed.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from verdict.modules.analysis import comparisons, query
from verdict.modules.analysis.comparisons import MetricRef, Role
from verdict.modules.analysis.domain import checks
from verdict.modules.analysis.domain.run import Plan, run

pytestmark = pytest.mark.stage_7

PRIMARY, SECONDARY, GUARD = "m-primary", "m-secondary", "m-guard"


def frame(
    groups: dict[str, int],
    values: dict[str, Any],
    *,
    seed: int = 7,
    segment: list[str] | None = None,
    ratio: bool = False,
) -> pd.DataFrame:
    """Строка на единицу; `values[вариант]` — функция rng, n → значения."""
    rng = np.random.default_rng(seed)
    parts = []
    start = 0
    for name, size in groups.items():
        part = pd.DataFrame(
            {query.UNIT: np.arange(start, start + size), query.VARIANT: name, query.SEEN: 1}
        )
        if ratio:
            numerator, denominator = values[name](rng, size)
            part["numerator"], part["denominator"] = numerator, denominator
        else:
            part["value"] = values[name](rng, size)
        if segment is not None:
            part[query.segment_column(0)] = rng.choice(segment, size=size)
        parts.append(part)
        start += size
    return pd.concat(parts, ignore_index=True)


def binary(p: float) -> Any:
    return lambda rng, n: (rng.random(n) < p).astype(int)


def plan(
    metrics: list[MetricRef],
    *,
    variants: int = 2,
    planned: int | None = None,
    segments: list[str] | None = None,
    directions: dict[str, str] | None = None,
    instructions: list[dict[str, Any]] | None = None,
    shares: tuple[float, ...] = (),
) -> Plan:
    return Plan(
        analysis=comparisons.build(metrics, variants=variants),
        control="control",
        segments=segments or [],
        shares=shares,
        planned_per_group=planned,
        directions=directions or {},
        instructions=instructions or [],
    )


def compute(frames: dict[str, pd.DataFrame], plan_: Plan) -> tuple[Any, list[str]]:
    names: list[str] = []
    outcome = run(frames, plan_, lambda name, _details: names.append(name))
    return outcome, names


def metric(outcome: Any, metric_id: str) -> dict[str, Any]:
    return next(m for m in outcome.results["metrics"] if m["metric_id"] == metric_id)


PROPORTION = [MetricRef(PRIMARY, "proportion", Role.PRIMARY)]


# --- эффект есть / эффекта нет --------------------------------------------------------------


def test_an_effect_is_found_and_matches_an_independent_z_test() -> None:
    data = frame(
        {"control": 20_000, "variant": 20_000}, {"control": binary(0.10), "variant": binary(0.12)}
    )
    outcome, steps = compute({PRIMARY: data}, plan(PROPORTION, planned=15_000))

    assert steps == ["checks", "effects", "segments", "verdict"]
    assert outcome.questions == []
    [row] = metric(outcome, PRIMARY)["comparisons"]
    c = data[data.variant == "control"].value
    t = data[data.variant == "variant"].value
    pooled = (c.sum() + t.sum()) / (len(c) + len(t))
    se_pooled = math.sqrt(pooled * (1 - pooled) * (1 / len(c) + 1 / len(t)))
    z = (t.mean() - c.mean()) / se_pooled
    assert row["p_value"] == pytest.approx(2 * stats.norm.sf(abs(z)), rel=1e-9)
    # Интервал обращает тот же z-тест — на объединённой ошибке, как и p-value.
    margin = stats.norm.ppf(0.975) * se_pooled
    assert row["ci_low"] == pytest.approx(t.mean() - c.mean() - margin, rel=1e-9)
    assert row["significant"] is True
    assert row["outcome"] == "better"
    assert metric(outcome, PRIMARY)["method"] == "z_test_proportions"
    assert outcome.results["verdict"]["code"] == "ship"
    assert outcome.results["verdict"]["variant"] == "variant"


def test_no_effect_with_the_planned_sample_is_no_effect() -> None:
    data = frame(
        {"control": 20_000, "variant": 20_000},
        {"control": binary(0.1), "variant": binary(0.1)},
        seed=3,
    )
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION, planned=15_000))
    [row] = metric(outcome, PRIMARY)["comparisons"]
    assert row["significant"] is False
    assert outcome.results["verdict"]["code"] == "no_effect"


def test_a_harmful_variant_is_rolled_back() -> None:
    data = frame(
        {"control": 20_000, "variant": 20_000}, {"control": binary(0.12), "variant": binary(0.10)}
    )
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION))
    assert outcome.results["verdict"]["code"] == "rollback"


def test_lower_is_better_flips_the_reading() -> None:
    data = frame(
        {"control": 20_000, "variant": 20_000}, {"control": binary(0.12), "variant": binary(0.10)}
    )
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION, directions={PRIMARY: "down"}))
    assert metric(outcome, PRIMARY)["comparisons"][0]["outcome"] == "better"
    assert outcome.results["verdict"]["code"] == "ship"


# --- среднее и отношение -------------------------------------------------------------------


def test_a_mean_is_welch_as_scipy_computes_it() -> None:
    data = frame(
        {"control": 3000, "variant": 3000},
        {
            "control": lambda rng, n: rng.lognormal(3.0, 1.0, n),
            "variant": lambda rng, n: rng.lognormal(3.05, 1.1, n),
        },
    )
    metrics = [MetricRef(PRIMARY, "mean", Role.PRIMARY)]
    outcome, _ = compute({PRIMARY: data}, plan(metrics))
    [row] = metric(outcome, PRIMARY)["comparisons"]
    c = data[data.variant == "control"].value
    t = data[data.variant == "variant"].value
    expected = stats.ttest_ind(c, t, equal_var=False)
    assert metric(outcome, PRIMARY)["method"] == "welch_t_test"
    assert row["p_value"] == pytest.approx(expected.pvalue, rel=1e-9)
    assert row["absolute_diff"] == pytest.approx(t.mean() - c.mean())
    assert metric(outcome, PRIMARY)["outliers"]["method"] == "iqr"


def test_a_ratio_is_the_delta_method() -> None:
    def orders(p: float) -> Any:
        def make(rng: Any, n: int) -> tuple[Any, Any]:
            sessions = rng.poisson(5, n) + 1
            return rng.binomial(sessions, p), sessions

        return make

    data = frame(
        {"control": 5000, "variant": 5000},
        {"control": orders(0.20), "variant": orders(0.22)},
        ratio=True,
    )
    metrics = [MetricRef(PRIMARY, "ratio", Role.PRIMARY)]
    outcome, _ = compute({PRIMARY: data}, plan(metrics))
    [row] = metric(outcome, PRIMARY)["comparisons"]

    def delta(group: pd.DataFrame) -> tuple[float, float]:
        n, d = group.numerator.to_numpy(float), group.denominator.to_numpy(float)
        r = n.sum() / d.sum()
        lin = (n - r * d) / d.mean()
        return r, lin.var(ddof=1) / len(n)

    rc, vc = delta(data[data.variant == "control"])
    rt, vt = delta(data[data.variant == "variant"])
    z = (rt - rc) / math.sqrt(vc + vt)
    assert metric(outcome, PRIMARY)["method"] == "delta_method"
    assert row["control_mean"] == pytest.approx(rc)
    assert row["absolute_diff"] == pytest.approx(rt - rc)
    assert row["p_value"] == pytest.approx(2 * stats.norm.sf(abs(z)), rel=1e-6)
    assert outcome.results["verdict"]["code"] == "ship"


def test_units_without_a_denominator_leave_the_ratio() -> None:
    data = frame(
        {"control": 500, "variant": 500},
        {
            name: (lambda rng, n: (rng.poisson(1, n), rng.poisson(1, n)))
            for name in ("control", "variant")
        },
        ratio=True,
    )
    metrics = [MetricRef(PRIMARY, "ratio", Role.PRIMARY)]
    outcome, _ = compute({PRIMARY: data}, plan(metrics))
    zero = int((data.denominator == 0).sum())
    assert outcome.results["checks"]["nulls"][PRIMARY]["units"] == zero
    row = metric(outcome, PRIMARY)["comparisons"][0]
    assert row["n_control"] + row["n_treatment"] == len(data) - zero


# --- данные расходятся с планом: вопросы --------------------------------------------------


def test_srm_is_a_question_and_a_deviation() -> None:
    data = frame(
        {"control": 10_000, "variant": 9_000}, {"control": binary(0.1), "variant": binary(0.1)}
    )
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION))
    assert [q["code"] for q in outcome.questions] == ["srm"]
    assert outcome.questions[0]["options"] == ["continue", "stop"]
    assert outcome.results["checks"]["srm"]["has_srm"] is True
    assert stats.chisquare([10_000, 9_000]).pvalue == pytest.approx(
        outcome.results["checks"]["srm"]["p_value"]
    )
    assert "srm" in outcome.results["verdict"]["caveats"]


def test_planned_unequal_shares_are_not_srm() -> None:
    data = frame(
        {"control": 9_000, "variant": 1_000}, {"control": binary(0.1), "variant": binary(0.1)}
    )
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION, shares=(0.9, 0.1)))
    assert outcome.questions == []


def test_an_undersampled_test_is_inconclusive_not_no_effect() -> None:
    data = frame(
        {"control": 2_000, "variant": 2_000}, {"control": binary(0.1), "variant": binary(0.1)}
    )
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION, planned=10_000))
    assert [q["code"] for q in outcome.questions] == ["undersampled"]
    assert outcome.results["checks"]["sample"]["reached"] == pytest.approx(0.2)
    assert outcome.results["verdict"]["code"] == "inconclusive"


def test_units_in_two_groups_are_excluded() -> None:
    data = frame(
        {"control": 5_000, "variant": 5_000}, {"control": binary(0.1), "variant": binary(0.1)}
    )
    few = data.copy()
    few.loc[:9, query.SEEN] = 2
    outcome, _ = compute({PRIMARY: few}, plan(PROPORTION))
    assert outcome.questions == []
    assert outcome.results["groups"]["control"] == 4_990
    assert outcome.results["deviations"] == [{"code": "overlap", "units": 10, "share": 0.001}]

    many = data.copy()
    # Поровну из обеих групп: иначе исключение само сделало бы SRM.
    many.loc[:249, query.SEEN] = 2
    many.loc[5000:5249, query.SEEN] = 2
    outcome, _ = compute({PRIMARY: many}, plan(PROPORTION))
    assert [q["code"] for q in outcome.questions] == ["overlap"]


def test_a_metric_that_matches_no_unit_is_a_question() -> None:
    data = frame(
        {"control": 1000, "variant": 1000}, {"control": binary(0.1), "variant": binary(0.1)}
    )
    data["value"] = np.nan
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION))
    assert [q["id"] for q in outcome.questions] == [f"nulls_high:{PRIMARY}"]


def test_more_variants_than_planned_is_a_question() -> None:
    groups = {"control": 2000, "variant": 2000, "extra": 2000}
    data = frame(groups, {name: binary(0.1) for name in groups})
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION))
    assert "variants_mismatch" in [q["code"] for q in outcome.questions]


@pytest.mark.parametrize(
    ("groups", "code"),
    [
        ({"a": 100, "b": 100}, "analysis_control_missing"),
        ({"control": 100}, "analysis_one_variant"),
    ],
)
def test_data_without_a_comparison_is_refused(groups: dict[str, int], code: str) -> None:
    data = frame(groups, {name: binary(0.1) for name in groups})
    with pytest.raises(checks.DataProblem) as failure:
        compute({PRIMARY: data}, plan(PROPORTION))
    assert failure.value.code == code


# --- поправки и ограничители ---------------------------------------------------------------


def test_several_variants_take_bonferroni() -> None:
    groups = {"control": 10_000, "a": 10_000, "b": 10_000}
    data = frame(groups, {"control": binary(0.1), "a": binary(0.105), "b": binary(0.1)})
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION, variants=3))
    primary = metric(outcome, PRIMARY)
    assert primary["correction"] == "bonferroni"
    for row in primary["comparisons"]:
        assert row["p_adjusted"] == pytest.approx(min(1.0, row["p_value"] * 2))
        assert row["ci_level"] == pytest.approx(1 - 0.025)


def test_a_worse_guardrail_turns_a_win_into_a_tradeoff() -> None:
    groups = {"control": 20_000, "variant": 20_000}
    frames = {
        PRIMARY: frame(groups, {"control": binary(0.10), "variant": binary(0.12)}),
        GUARD: frame(groups, {"control": binary(0.05), "variant": binary(0.07)}, seed=11),
        SECONDARY: frame(groups, {"control": binary(0.3), "variant": binary(0.3)}, seed=12),
    }
    metrics = [
        MetricRef(PRIMARY, "proportion", Role.PRIMARY),
        MetricRef(SECONDARY, "proportion", Role.SECONDARY),
        MetricRef(GUARD, "proportion", Role.GUARDRAIL),
    ]
    outcome, _ = compute(frames, plan(metrics, directions={GUARD: "down"}))
    assert metric(outcome, GUARD)["correction"] == "benjamini_hochberg"
    verdict = outcome.results["verdict"]
    assert verdict["code"] == "tradeoff"
    assert verdict["guardrails_worse"] == {"variant": [GUARD]}


# --- выбросы, сегменты, инструкции ---------------------------------------------------------


def test_outliers_are_reported_and_clipped_only_by_an_instruction() -> None:
    def revenue(rng: Any, n: int) -> Any:
        values = rng.exponential(100, n)
        values[:5] = 1_000_000
        return values

    data = frame({"control": 2000, "variant": 2000}, {"control": revenue, "variant": revenue})
    metrics = [MetricRef(PRIMARY, "mean", Role.PRIMARY)]
    outcome, _ = compute({PRIMARY: data}, plan(metrics))
    assert metric(outcome, PRIMARY)["outliers"]["units"] >= 10
    raw = metric(outcome, PRIMARY)["comparisons"][0]["control_mean"]

    rule = [{"type": "outliers", "rule": "winsorize", "upper_q": 0.99}]
    outcome, _ = compute({PRIMARY: data}, plan(metrics, instructions=rule))
    assert metric(outcome, PRIMARY)["comparisons"][0]["control_mean"] < raw / 10


def test_segments_are_tested_and_excluded_values_leave_the_data() -> None:
    data = frame(
        {"control": 6000, "variant": 6000},
        {"control": binary(0.1), "variant": binary(0.12)},
        segment=["ios", "android", "web"],
    )
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION, segments=["platform"]))
    [report] = outcome.results["segments"]
    assert report["segment"] == "platform"
    assert {item["value"] for item in report["effects"]} == {"ios", "android", "web"}
    assert report["heterogeneity_p"] is not None

    drop = [{"type": "exclude_segment_values", "segment": "platform", "values": ["web"]}]
    outcome, _ = compute(
        {PRIMARY: data}, plan(PROPORTION, segments=["platform"], instructions=drop)
    )
    [report] = outcome.results["segments"]
    assert {item["value"] for item in report["effects"]} == {"ios", "android"}
    assert sum(outcome.results["groups"].values()) == int(
        (data[query.segment_column(0)] != "web").sum()
    )


def test_a_segment_like_an_identifier_is_not_reported() -> None:
    data = frame(
        {"control": 3000, "variant": 3000}, {"control": binary(0.1), "variant": binary(0.1)}
    )
    data[query.segment_column(0)] = data[query.UNIT].astype(str)
    outcome, _ = compute({PRIMARY: data}, plan(PROPORTION, segments=["user_city"]))
    [report] = outcome.results["segments"]
    assert report["skipped_reason"] == "too_many_values"
    assert report["effects"] == []
