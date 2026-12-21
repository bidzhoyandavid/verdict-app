"""Эффект варианта против контроля по методу плана, поправки, выбросы, сегменты.

Метод не выбирается здесь — он записан в замороженном плане (`comparisons`):
доля — z-тест двух долей, среднее — t-тест Уэлча, отношение — дельта-метод.
Интервал обращает тот же тест, поэтому интервал и p-value не спорят. При
поправке Бонферрони интервал строится на поправленном уровне; при
Бенджамини–Хохберге — на исходном (у BH нет согласованного интервала), а
значимость решает поправленное p-value.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
from abex.analysis.segments import segment_effects
from abex.data.outliers import detect_outliers
from abex.stats.analytic_ci import proportions_ci, t_test_ci
from abex.stats.frequentist import t_test, z_test_proportions_from_series
from abex.stats.multiple_testing import benjamini_hochberg, bonferroni
from abex.stats.ratio import linearize_groups
from scipy import stats as sps

from verdict.modules.analysis import query
from verdict.modules.analysis.comparisons import Correction, Method
from verdict.modules.analysis.domain.numbers import clean

# Выбросы только показываются: правило выбросов — отклонение от плана (15.5),
# его вводит инструкция и подтверждает аналитик. Порог 3 IQR — «далеко за
# усами», а не обычный хвост выручки.
OUTLIER_IQR = 3.0
SEGMENT_MIN_UNITS = 30
# Срез с сотнями значений — не сегмент, а почти идентификатор: его значения
# в результат (а дальше — в модель) не идут.
SEGMENT_MAX_VALUES = 50


def compare(
    frame: pd.DataFrame, *, method: str, control: str, treatment: str, alpha: float
) -> dict[str, Any]:
    """Сравнение одного варианта с контролем: средние, разница, интервал, p."""
    c = frame[frame[query.VARIANT] == control]
    t = frame[frame[query.VARIANT] == treatment]
    if method == Method.DELTA:
        return _delta(c, t, alpha)
    values_c, values_t = c["value"].astype(float), t["value"].astype(float)
    if len(values_c) < 2 or len(values_t) < 2:
        return _empty(len(values_c), len(values_t))
    if method == Method.Z_TEST:
        result = z_test_proportions_from_series(values_c, values_t)
        low, high = proportions_ci(values_c, values_t, alpha=alpha)
    else:
        result = t_test(values_c, values_t)
        low, high = t_test_ci(values_c, values_t, alpha=alpha)
    mean_c, mean_t = float(values_c.mean()), float(values_t.mean())
    return _effect(len(values_c), len(values_t), mean_c, mean_t, low, high, result.p_value)


def _delta(c: pd.DataFrame, t: pd.DataFrame, alpha: float) -> dict[str, Any]:
    """Отношение сумм и его дисперсия дельта-методом, z-тест разницы отношений.

    Var(R) ≈ (Var n − 2R·Cov(n, d) + R²·Var d) / (k · mean(d)²) — та же
    формула, что у обёртки метрики в хранилище (`catalog/contract.py`).
    """
    if len(c) < 2 or len(t) < 2:
        return _empty(len(c), len(t))
    ratio_c, var_c = _ratio(c)
    ratio_t, var_t = _ratio(t)
    se = math.sqrt(var_c + var_t)
    diff = ratio_t - ratio_c
    if not se:
        return _empty(len(c), len(t))
    z = sps.norm.ppf(1 - alpha / 2)
    p_value = float(2 * sps.norm.sf(abs(diff / se)))
    return _effect(len(c), len(t), ratio_c, ratio_t, diff - z * se, diff + z * se, p_value)


def _ratio(group: pd.DataFrame) -> tuple[float, float]:
    numerator = group["numerator"].to_numpy(dtype=float)
    denominator = group["denominator"].to_numpy(dtype=float)
    mean_n, mean_d = numerator.mean(), denominator.mean()
    ratio = mean_n / mean_d
    var_n, var_d = numerator.var(ddof=1), denominator.var(ddof=1)
    cov = np.cov(numerator, denominator, ddof=1)[0, 1]
    variance = (var_n - 2 * ratio * cov + ratio**2 * var_d) / (len(group) * mean_d**2)
    return float(ratio), float(max(variance, 0.0))


def _effect(
    n_c: int, n_t: int, mean_c: float, mean_t: float, low: float, high: float, p: float
) -> dict[str, Any]:
    diff = mean_t - mean_c
    return {
        "n_control": n_c,
        "n_treatment": n_t,
        "control_mean": clean(mean_c),
        "treatment_mean": clean(mean_t),
        "absolute_diff": clean(diff),
        "relative_lift": clean(diff / mean_c) if mean_c else None,
        "ci_low": clean(low),
        "ci_high": clean(high),
        "p_value": clean(p),
    }


def _empty(n_c: int, n_t: int) -> dict[str, Any]:
    """Сравнить нечем (меньше двух единиц): числа пустые, а не выдуманные."""
    return {
        "n_control": n_c,
        "n_treatment": n_t,
        "control_mean": None,
        "treatment_mean": None,
        "absolute_diff": None,
        "relative_lift": None,
        "ci_low": None,
        "ci_high": None,
        "p_value": None,
    }


def ci_alpha(alpha: float, correction: str, comparisons: int) -> float:
    """Уровень интервала: Бонферрони сужает его вместе с порогом p."""
    if correction == Correction.BONFERRONI and comparisons > 1:
        return alpha / comparisons
    return alpha


def adjust(rows: list[dict[str, Any]], *, correction: str, alpha: float) -> None:
    """Поправить p-value сравнений одной роли и отметить значимые."""
    tested = [row for row in rows if row["p_value"] is not None]
    for row in rows:
        row["p_adjusted"] = None
        row["significant"] = False
    if not tested:
        return
    p_values = [float(row["p_value"]) for row in tested]
    if correction == Correction.BONFERRONI:
        adjusted = bonferroni(p_values, alpha=alpha).adjusted_p_values
    elif correction == Correction.BH:
        adjusted = benjamini_hochberg(p_values, alpha=alpha).adjusted_p_values
    else:
        adjusted = p_values
    for row, value in zip(tested, adjusted, strict=True):
        row["p_adjusted"] = clean(value)
        row["significant"] = bool(value < alpha)


def outliers(frame: pd.DataFrame, *, metric_type: str) -> dict[str, Any] | None:
    """Доля выбросов среднего и отношения — для вывода, а не для обработки."""
    if metric_type == "proportion":
        return None
    column = "numerator" if metric_type == "ratio" else "value"
    mask = detect_outliers(frame[column].astype(float), method="iqr", threshold=OUTLIER_IQR)
    return {
        "method": "iqr",
        "threshold": OUTLIER_IQR,
        "units": int(mask.sum()),
        "share": clean(mask.mean()) if len(mask) else 0.0,
    }


def segments(
    frame: pd.DataFrame,
    *,
    metric_type: str,
    columns: list[tuple[str, str]],
    control: str,
    treatment: str,
    alpha: float,
) -> list[dict[str, Any]]:
    """Эффект главной метрики по срезам и тест на различие срезов (`abex`).

    Отношение линеаризуется вокруг общего отношения обеих групп — так
    требует `abex.segment_effects`, и так же считается общий эффект.
    """
    data = frame[frame[query.VARIANT].isin([control, treatment])].copy()
    if metric_type == "ratio":
        c = data[query.VARIANT] == control
        lin = linearize_groups(
            data.loc[c, "numerator"],
            data.loc[c, "denominator"],
            data.loc[~c, "numerator"],
            data.loc[~c, "denominator"],
        )
        data["value"] = pd.concat([lin.control_linearized, lin.treatment_linearized])
        method = "t_test"
    else:
        method = "z_proportions" if metric_type == "proportion" else "t_test"
    reports: list[dict[str, Any]] = []
    for name, column in columns:
        if column not in data:
            continue
        distinct = data[column].nunique(dropna=True)
        if distinct > SEGMENT_MAX_VALUES:
            reports.append(
                {
                    "segment": name,
                    "variant": treatment,
                    "skipped_reason": "too_many_values",
                    "values": int(distinct),
                    "effects": [],
                }
            )
            continue
        if distinct < 2:
            continue
        sliced = data.assign(**{column: data[column].astype("string")})
        report = segment_effects(
            sliced,
            value="value",
            group=query.VARIANT,
            segment=column,
            control=control,
            treatment=treatment,
            method=method,
            alpha=alpha,
            correction="bh",
            min_units=SEGMENT_MIN_UNITS,
        )
        reports.append(
            {
                "segment": name,
                "variant": treatment,
                "method": report.method,
                # У отношения срезы считаются на линеаризованных значениях:
                # разница — в их единицах, а не в единицах отношения.
                "scale": "linearized" if metric_type == "ratio" else "metric",
                "correction": report.correction,
                "heterogeneity_p": clean(report.heterogeneity_p),
                "skipped": len(report.skipped),
                "dropped_units": int(report.dropped_rows),
                "effects": [
                    {
                        "value": str(item.segment),
                        "n_control": int(item.n_control),
                        "n_treatment": int(item.n_treatment),
                        "absolute_diff": clean(item.absolute_diff),
                        "relative_lift": clean(item.relative_lift)
                        if metric_type != "ratio"
                        else None,
                        "ci_low": clean(item.ci_low),
                        "ci_high": clean(item.ci_high),
                        "p_value": clean(item.p_value),
                        "p_adjusted": clean(item.p_adjusted),
                        "significant": bool(item.significant),
                    }
                    for item in report.segments
                ],
            }
        )
    return reports
