"""Строки метрики по дням (ADR-0006): свёртка по единице и динамика для отчёта.

SQL метрики с колонкой `day` отдаёт строку на единицу × день. Весь расчёт по
плану идёт по единице, поэтому строки сначала сворачиваются: дни складываются,
у доли — максимум (сконвертировалась хоть в один день).

Динамика — только для отчёта (S12, S12b), вывод по ней не делается:
- метрика по дням по группам — что происходило в каждый день теста;
- накопленный эффект — тот же расчёт по методу плана, но по значениям единиц,
  накопленным к концу дня. К последнему дню он совпадает с итоговым эффектом:
  тот же набор единиц, те же пропуски и то же правило выбросов.

Наружу идут только числа по группе и дню: ни единиц, ни их значений.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from verdict.modules.analysis import query
from verdict.modules.analysis.domain import effects
from verdict.modules.analysis.domain.numbers import clean

# Дальше ~квартала точки по дням сливаются в шум, а результат растёт: такой
# тест показывается без динамики, с причиной.
MAX_DAYS = 120


class Skipped:
    NO_DAY = "no_day"
    NO_DAYS = "no_days"
    TOO_MANY_DAYS = "too_many_days"


@dataclass(frozen=True, slots=True)
class Split:
    units: pd.DataFrame
    # Строки «единица × день» с измерениями метрики; None — у метрики нет дня.
    days: pd.DataFrame | None


def measures(metric_type: str) -> tuple[str, ...]:
    return query.metric_columns(metric_type)


def split(frame: pd.DataFrame, *, metric_type: str) -> Split:
    """Таблица запроса → строка на единицу и, если есть день, строки по дням."""
    if query.DAY not in frame:
        return Split(units=frame, days=None)
    columns = measures(metric_type)
    unit_level = [name for name in frame.columns if name != query.DAY and name not in columns]
    grouped = frame.groupby(query.UNIT, sort=False, dropna=True)
    # Вариант, срезы и `variants_seen` у строк одной единицы одинаковы: их
    # собрал запрос назначений до join с метрикой.
    units = grouped[unit_level[1:]].first() if len(unit_level) > 1 else grouped.size().to_frame()
    units = units.reset_index()[unit_level]
    reduce = "max" if metric_type == "proportion" else "sum"
    for name in columns:
        values = pd.to_numeric(frame[name], errors="coerce")
        # min_count=1: единица без значений остаётся пустой — что с ней делать,
        # решает правило пропусков, как и без дней.
        if reduce == "max":
            collapsed = values.groupby(frame[query.UNIT], sort=False).max()
        else:
            collapsed = values.groupby(frame[query.UNIT], sort=False).sum(min_count=1)
        units[name] = units[query.UNIT].map(collapsed)
    days = frame[[query.UNIT, query.DAY, *columns]].copy()
    days[query.DAY] = _as_day(days[query.DAY])
    days = days[days[query.DAY].notna()]
    return Split(units=units, days=days)


def _as_day(values: pd.Series) -> pd.Series:
    """День как его дал SQL клиента: в его поясе, без перевода в UTC."""
    parsed = pd.to_datetime(values, errors="coerce")
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        parsed = parsed.dt.tz_localize(None)
    return parsed.dt.normalize()


def compute(
    days: pd.DataFrame | None,
    units: pd.DataFrame,
    *,
    metric_type: str,
    method: str,
    control: str,
    treatments: list[str],
    alpha: float,
    upper: float | None,
) -> dict[str, Any]:
    """Динамика метрики по её итоговой таблице `units` (после всех правил плана).

    `upper` — порог подтверждённого правила выбросов: накопленные значения
    обрезаются им же, иначе последний день разошёлся бы с итогом.
    """
    if days is None:
        return {"skipped": Skipped.NO_DAY}
    columns = measures(metric_type)
    position = pd.Series(np.arange(len(units)), index=units[query.UNIT].to_numpy())
    rows = days[days[query.UNIT].isin(position.index)]
    calendar = sorted(rows[query.DAY].unique())
    if not calendar:
        return {"skipped": Skipped.NO_DAYS}
    if len(calendar) > MAX_DAYS:
        return {"skipped": Skipped.TOO_MANY_DAYS, "days": len(calendar)}

    variants = units[query.VARIANT].to_numpy()
    groups = [control, *treatments]
    sizes = {name: int((variants == name).sum()) for name in groups}
    running = {name: np.zeros(len(units)) for name in columns}
    daily: dict[str, list[float | None]] = {name: [] for name in groups}
    cumulative: dict[str, list[dict[str, Any]]] = {name: [] for name in treatments}

    for _, chunk in rows.groupby(query.DAY, sort=True):
        at = position.loc[chunk[query.UNIT].to_numpy()].to_numpy()
        today = {
            name: pd.to_numeric(chunk[name], errors="coerce").fillna(0).to_numpy(float)
            for name in columns
        }
        for name in columns:
            if metric_type == "proportion":
                np.maximum.at(running[name], at, today[name])
            else:
                np.add.at(running[name], at, today[name])
        _daily(daily, today, variants[at], groups, sizes, metric_type)
        frame = pd.DataFrame({query.VARIANT: variants})
        for name in columns:
            values = running[name]
            if upper is not None and name in ("value", "numerator"):
                values = np.minimum(values, upper)
            frame[name] = values
        for name in treatments:
            row = effects.compare(
                frame, method=method, control=control, treatment=name, alpha=alpha
            )
            cumulative[name].append(
                {key: row[key] for key in ("absolute_diff", "relative_lift", "ci_low", "ci_high")}
            )
    return {
        "days": [pd.Timestamp(day).date().isoformat() for day in calendar],
        "daily": daily,
        "cumulative": cumulative,
        "ci_level": clean(1 - alpha),
    }


def _daily(
    daily: dict[str, list[float | None]],
    today: dict[str, np.ndarray],
    variants: np.ndarray,
    groups: list[str],
    sizes: dict[str, int],
    metric_type: str,
) -> None:
    """Метрика одного дня по группе: доля и среднее — на всю группу, отношение —
    сумма числителя к сумме знаменателя этого дня."""
    for name in groups:
        mask = variants == name
        if metric_type == "ratio":
            denominator = float(today["denominator"][mask].sum())
            value = float(today["numerator"][mask].sum()) / denominator if denominator else None
        else:
            value = float(today["value"][mask].sum()) / sizes[name] if sizes[name] else None
        daily[name].append(clean(value) if value is not None else None)
