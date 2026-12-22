"""Распределение метрики по группам — для графика отчёта (S12b), не для вывода.

Наружу идут только счётчики по корзинам с общими границами для всех групп:
ни единиц, ни их значений. Хвосты за 0,5 % и 99,5 % квантилями собраны в
«ниже» и «выше» — иначе один кит растягивает ось, и всё распределение
сжимается в одну корзину.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from verdict.modules.analysis import query
from verdict.modules.analysis.domain.numbers import clean

BINS = 30
TAIL = 0.005


def histogram(frame: pd.DataFrame, *, metric_type: str, groups: list[str]) -> dict[str, Any] | None:
    """Гистограмма значений единиц. У доли распределения нет — только 0 и 1."""
    if metric_type == "proportion" or frame.empty:
        return None
    if metric_type == "ratio":
        # Отношение единицы — для картины разброса; эффект считается по сумме, а не по ним.
        values = (frame["numerator"] / frame["denominator"]).to_numpy(float)
        scale = "unit_ratio"
    else:
        values = frame["value"].to_numpy(float)
        scale = "unit"
    finite = np.isfinite(values)
    if not finite.any():
        return None
    low, high = np.quantile(values[finite], [TAIL, 1 - TAIL])
    if not high > low:
        return None
    edges = np.linspace(low, high, BINS + 1)
    variants = frame[query.VARIANT].to_numpy()
    counts: dict[str, list[int]] = {}
    below: dict[str, int] = {}
    above: dict[str, int] = {}
    for name in groups:
        own = values[(variants == name) & finite]
        inside = own[(own >= low) & (own <= high)]
        counts[name] = [int(count) for count in np.histogram(inside, bins=edges)[0]]
        below[name] = int((own < low).sum())
        above[name] = int((own > high).sum())
    return {
        "scale": scale,
        "edges": [clean(float(edge)) for edge in edges],
        "counts": counts,
        "below": below,
        "above": above,
    }
