"""Предрасчёт и пересечения (T7, T8).

Главная проверка здесь — контрольный набор этапа: «предрасчёт сверяется с
независимым расчётом мощности на эталонных значениях». Независимый — значит не
той же формулой: мощность измеряется симуляцией теста на найденном размере
выборки. Если формула врёт, доля отвергнутых нулевых гипотез уедет от 0.8.
"""

from __future__ import annotations

import uuid
from statistics import NormalDist

import numpy as np
import pytest

from verdict.core.errors import ConflictError
from verdict.modules.analysis import power
from verdict.modules.analysis.power import Baseline, Design, EffectKind

# Класс модели зовётся Test, и pytest считает его тестовым классом даже под
# псевдонимом — поэтому берём его через модуль: models.Test.
from verdict.modules.tests import models, overlaps
from verdict.modules.tests.models import Platform
from verdict.modules.tests.overlaps import OverlapLevel, OverlapReason

pytestmark = pytest.mark.stage_4

SEED = 20261217
SIMULATIONS = 4000


def simulated_power_proportion(
    baseline: float, mde: float, n_per_group: int, alpha: float
) -> float:
    """Доля прогонов, где двухвыборочный z-тест долей нашёл эффект.

    Независимо от `abex`: здесь только генерация данных и сам критерий.
    """
    rng = np.random.default_rng(SEED)
    control = rng.binomial(n_per_group, baseline, SIMULATIONS) / n_per_group
    treatment = rng.binomial(n_per_group, baseline + mde, SIMULATIONS) / n_per_group
    pooled = (control + treatment) / 2
    standard_error = np.sqrt(2 * pooled * (1 - pooled) / n_per_group)
    # Вырожденные прогоны (нулевая дисперсия) считаем как «эффект не найден».
    with np.errstate(divide="ignore", invalid="ignore"):
        statistic = np.abs(treatment - control) / standard_error
    critical = _critical(alpha)
    return float(np.mean(np.nan_to_num(statistic) > critical))


def simulated_power_mean(std: float, mde: float, n_per_group: int, alpha: float) -> float:
    rng = np.random.default_rng(SEED)
    control = rng.normal(0.0, std, (SIMULATIONS, n_per_group)).mean(axis=1)
    treatment = rng.normal(mde, std, (SIMULATIONS, n_per_group)).mean(axis=1)
    standard_error = std * np.sqrt(2 / n_per_group)
    statistic = np.abs(treatment - control) / standard_error
    critical = _critical(alpha)
    return float(np.mean(statistic > critical))


def _critical(alpha: float) -> float:
    """Критическое значение из стандартной библиотеки: симуляция не должна
    опираться на тот же scipy, которым считает `abex`."""
    return NormalDist().inv_cdf(1 - alpha / 2)


def test_proportion_estimate_matches_a_simulation() -> None:
    result = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.10, units_per_day=5000),
        effect=0.20,  # +20 % от базовой доли, то есть 0.10 → 0.12
    )

    assert result.mde_absolute == pytest.approx(0.02)
    measured = simulated_power_proportion(
        baseline=0.10, mde=0.02, n_per_group=result.sample_per_group, alpha=result.alpha
    )
    assert measured == pytest.approx(0.8, abs=0.03)


def test_mean_estimate_matches_a_simulation() -> None:
    result = power.estimate(
        metric_type="mean",
        baseline=Baseline(value=1200.0, std=900.0, units_per_day=2000),
        effect=60.0,
        effect_kind=EffectKind.ABSOLUTE,
    )

    measured = simulated_power_mean(
        std=900.0, mde=60.0, n_per_group=result.sample_per_group, alpha=result.alpha
    )
    assert measured == pytest.approx(0.8, abs=0.03)


def test_duration_follows_the_daily_traffic() -> None:
    fast = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.2, units_per_day=10_000),
        effect=0.1,
    )
    slow = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.2, units_per_day=1_000),
        effect=0.1,
    )

    import math

    assert fast.sample_total == slow.sample_total
    # Срок — округление вверх от «сколько дней набирается выборка».
    assert fast.days == math.ceil(fast.sample_total / 10_000)
    assert slow.days == math.ceil(slow.sample_total / 1_000)
    assert slow.days > fast.days


def test_without_traffic_the_sample_is_known_and_the_duration_is_not() -> None:
    """Особое состояние S8: подключения нет, базовое значение ввели руками."""
    result = power.estimate(metric_type="proportion", baseline=Baseline(value=0.3), effect=0.05)

    assert result.sample_total > 0
    assert result.days is None
    assert result.units_per_day is None


def test_smaller_effect_costs_more_users() -> None:
    small = power.estimate(metric_type="proportion", baseline=Baseline(value=0.1), effect=0.05)
    large = power.estimate(metric_type="proportion", baseline=Baseline(value=0.1), effect=0.20)

    assert small.sample_total > large.sample_total


def test_three_variants_correct_alpha_and_cost_more() -> None:
    two = power.estimate(
        metric_type="proportion", baseline=Baseline(value=0.1), effect=0.1, design=Design()
    )
    three = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.1),
        effect=0.1,
        design=Design(variants=3),
    )

    assert two.comparisons == 1
    assert three.comparisons == 2
    # Поправка на два сравнения: α делится, выборка растёт.
    assert three.alpha_per_comparison == pytest.approx(0.025)
    assert three.sample_per_group > two.sample_per_group
    assert three.sample_total > two.sample_total


def test_uneven_split_needs_more_people_than_an_even_one() -> None:
    even = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.1),
        effect=0.1,
        design=Design(shares=(0.5, 0.5)),
    )
    uneven = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.1),
        effect=0.1,
        design=Design(shares=(0.9, 0.1)),
    )

    assert uneven.sample_total > even.sample_total
    # Меньшая группа — та, по которой считается мощность сравнения.
    assert uneven.sample_per_group == pytest.approx(uneven.sample_total * 0.1, rel=0.01)


def test_uneven_split_keeps_the_promised_power() -> None:
    """Проверка поправки на доли: 90/10 должен дать те же 80 % мощности."""
    result = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.2),
        effect=0.1,
        design=Design(shares=(0.9, 0.1)),
    )
    control = int(result.sample_total * 0.9)
    variant = int(result.sample_total * 0.1)

    rng = np.random.default_rng(SEED)
    control_rate = rng.binomial(control, 0.2, SIMULATIONS) / control
    variant_rate = rng.binomial(variant, 0.2 * 1.1, SIMULATIONS) / variant
    pooled = (control_rate * control + variant_rate * variant) / (control + variant)
    standard_error = np.sqrt(pooled * (1 - pooled) * (1 / control + 1 / variant))
    statistic = np.abs(variant_rate - control_rate) / standard_error
    measured = float(np.mean(statistic > _critical(0.05)))

    assert measured == pytest.approx(0.8, abs=0.04)


def test_mde_for_days_is_the_inverse_of_the_estimate() -> None:
    baseline = Baseline(value=0.15, units_per_day=8_000)
    found = power.mde_for_days(metric_type="proportion", baseline=baseline, days=14)

    assert found.days is not None
    assert found.days <= 14
    # Обратная задача согласована с прямой: на найденном эффекте срок тот же.
    back = power.estimate(
        metric_type="proportion",
        baseline=baseline,
        effect=found.mde_absolute,
        effect_kind=EffectKind.ABSOLUTE,
    )
    assert back.days is not None
    assert back.days <= 14


def test_shorter_window_needs_a_bigger_effect() -> None:
    baseline = Baseline(value=0.15, units_per_day=8_000)
    week = power.mde_for_days(metric_type="proportion", baseline=baseline, days=7)
    month = power.mde_for_days(metric_type="proportion", baseline=baseline, days=28)

    assert week.mde_absolute > month.mde_absolute


def test_duration_is_capped_at_a_year() -> None:
    result = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.01, units_per_day=5),
        effect=0.01,
    )

    assert result.days == power.MAX_DAYS


def test_proportion_needs_a_baseline_inside_zero_and_one() -> None:
    with pytest.raises(ConflictError) as failure:
        power.estimate(metric_type="proportion", baseline=Baseline(value=0.0), effect=0.1)
    assert failure.value.code == "power_needs_baseline"


def test_mean_without_spread_is_refused() -> None:
    with pytest.raises(ConflictError) as failure:
        power.estimate(metric_type="mean", baseline=Baseline(value=100.0), effect=0.1)
    assert failure.value.code == "power_needs_std"


def test_effect_that_pushes_the_share_past_one_is_refused() -> None:
    with pytest.raises(ConflictError) as failure:
        power.estimate(
            metric_type="proportion",
            baseline=Baseline(value=0.9),
            effect=0.2,
            effect_kind=EffectKind.ABSOLUTE,
        )
    assert failure.value.code == "power_needs_effect"


@pytest.mark.parametrize("shares", [(1.0,), (0.5, 0.6), (0.5, 0.0, 0.5), (-0.5, 1.5)])
def test_bad_splits_are_refused(shares: tuple[float, ...]) -> None:
    with pytest.raises(ConflictError) as failure:
        power.estimate(
            metric_type="proportion",
            baseline=Baseline(value=0.1),
            effect=0.1,
            design=Design(shares=shares),
        )
    assert failure.value.code == "power_bad_split"


def test_estimate_serializes_for_the_plan_version() -> None:
    result = power.estimate(
        metric_type="proportion",
        baseline=Baseline(value=0.1, units_per_day=1000),
        effect=0.1,
    )
    data = result.as_dict()

    assert data["metric_type"] == "proportion"
    assert data["sample_per_group"] == result.sample_per_group
    assert data["shares"] == [0.5, 0.5]
    # Ключи читает экран S8 — состав фиксируем тестом.
    assert set(data) == {
        "metric_type",
        "baseline",
        "mde_absolute",
        "mde_relative",
        "alpha",
        "power",
        "comparisons",
        "alpha_per_comparison",
        "sample_per_group",
        "sample_total",
        "days",
        "units_per_day",
        "shares",
    }


# --- пересечения (T8) ----------------------------------------------------------------


def make_test(
    *,
    team_id: uuid.UUID,
    metric_id: uuid.UUID | None = None,
    platform: Platform = Platform.WEB,
    name: str = "Тест",
    status: str = "running",
) -> models.Test:
    """Тест в памяти: пересечения считаются без базы, по объектам."""
    return models.Test(
        id=uuid.uuid4(),
        company_id=uuid.uuid4(),
        team_id=team_id,
        name=name,
        status=status,
        platform=platform,
        primary_metric_id=metric_id,
    )


def test_same_metric_is_the_loudest_overlap() -> None:
    team = uuid.uuid4()
    metric = uuid.uuid4()
    planned = make_test(team_id=team, metric_id=metric, name="Мой")
    other = make_test(team_id=uuid.uuid4(), metric_id=metric, platform=Platform.IOS, name="Чужой")

    found = overlaps.find(planned, [other])

    assert len(found) == 1
    assert found[0].reasons == (OverlapReason.SAME_METRIC,)
    assert found[0].level is OverlapLevel.HIGH


def test_same_team_and_platform_are_quieter() -> None:
    team = uuid.uuid4()
    planned = make_test(team_id=team, metric_id=uuid.uuid4())
    same_team = make_test(team_id=team, metric_id=uuid.uuid4(), name="Соседний")

    found = overlaps.find(planned, [same_team])

    assert found[0].reasons == (OverlapReason.SAME_TEAM, OverlapReason.SAME_PLATFORM)
    assert found[0].level is OverlapLevel.MEDIUM


def test_overlaps_are_sorted_by_how_bad_they_are() -> None:
    team = uuid.uuid4()
    metric = uuid.uuid4()
    planned = make_test(team_id=team, metric_id=metric)
    quiet = make_test(team_id=uuid.uuid4(), metric_id=uuid.uuid4(), name="Тихий")
    loud = make_test(team_id=uuid.uuid4(), metric_id=metric, name="Громкий")

    found = overlaps.find(planned, [quiet, loud])

    assert [overlap.name for overlap in found] == ["Громкий", "Тихий"]


def test_a_test_does_not_overlap_with_itself() -> None:
    planned = make_test(team_id=uuid.uuid4(), metric_id=uuid.uuid4())

    assert overlaps.find(planned, [planned]) == []


def test_no_shared_metric_team_or_platform_means_no_overlap() -> None:
    planned = make_test(team_id=uuid.uuid4(), metric_id=uuid.uuid4(), platform=Platform.IOS)
    other = make_test(
        team_id=uuid.uuid4(), metric_id=uuid.uuid4(), platform=Platform.ANDROID, name="Другой"
    )

    assert overlaps.find(planned, [other]) == []


def test_overlaps_serialize_for_the_plan_and_the_api() -> None:
    team = uuid.uuid4()
    metric = uuid.uuid4()
    planned = make_test(team_id=team, metric_id=metric)
    other = make_test(team_id=team, metric_id=metric, name="Соседний")

    data = overlaps.as_dicts(overlaps.find(planned, [other]))

    assert data[0]["name"] == "Соседний"
    assert data[0]["level"] == "high"
    assert data[0]["reasons"] == ["same_metric", "same_team", "same_platform"]
    assert isinstance(data[0]["test_id"], str)
