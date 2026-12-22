"""Графики отчёта — Plotly JSON с бэкенда (tech-spec 3): фронт их только рисует.

Всё строится из результата прогона — агрегатов, а не строк. Подписи — на
языке того, кто смотрит. Эффекты разных метрик — на разных графиках: у
каждой свои единицы, и общая ось сравнила бы рубли с долями.
"""

from __future__ import annotations

import itertools
import json
from typing import Any

import plotly.graph_objects as go
from abex.viz._common import apply_layout, group_color
from abex.viz.intervals import plot_confidence_interval

_TEXT: dict[str, dict[str, str]] = {
    "effect": {"ru": "Эффект против контроля", "en": "Effect vs control"},
    "difference": {"ru": "Разница с контролем", "en": "Difference from control"},
    "cumulative": {"ru": "Накопленный эффект по дням", "en": "Cumulative effect by day"},
    "daily": {"ru": "Метрика по дням", "en": "Metric by day"},
    "day": {"ru": "День", "en": "Day"},
    "value": {"ru": "Значение", "en": "Value"},
    "distribution": {"ru": "Распределение по группам", "en": "Distribution by group"},
    "share": {"ru": "Доля единиц группы", "en": "Share of group units"},
    "segments": {"ru": "Эффект по сегментам", "en": "Effect by segment"},
    "interval": {"ru": "интервал", "en": "interval"},
}


def _t(key: str, locale: str) -> str:
    texts = _TEXT[key]
    return texts.get(locale) or texts["en"]


def _json(figure: Any) -> dict[str, Any]:
    """Figure → JSON без numpy: то, что уйдёт в ответ API как есть."""
    result: dict[str, Any] = json.loads(figure.to_json())
    return result


def effect(metric: dict[str, Any], *, name: str, locale: str) -> dict[str, Any] | None:
    """Эффект каждого варианта метрики с интервалом уровня плана (после поправки)."""
    rows = [
        {
            "metric": str(row["variant"]),
            "estimate": row["absolute_diff"],
            "ci_low": row["ci_low"],
            "ci_high": row["ci_high"],
            "significant": bool(row.get("significant")),
        }
        for row in metric["comparisons"]
        if row.get("absolute_diff") is not None
        and row.get("ci_low") is not None
        and row.get("ci_high") is not None
    ]
    if not rows:
        return None
    return _json(plot_confidence_interval(rows, title=f"{name}: {_t('effect', locale)}"))


def cumulative(metric: dict[str, Any], *, name: str, locale: str) -> dict[str, Any] | None:
    found = metric.get("dynamics") or {}
    if "cumulative" not in found:
        return None
    figure = go.Figure()
    days = found["days"]
    for index, (variant, points) in enumerate(found["cumulative"].items(), start=1):
        color = group_color(index)
        low = [point["ci_low"] for point in points]
        high = [point["ci_high"] for point in points]
        figure.add_trace(
            go.Scatter(
                x=days + days[::-1],
                y=high + low[::-1],
                fill="toself",
                fillcolor=color,
                opacity=0.15,
                line={"width": 0},
                hoverinfo="skip",
                name=f"{variant}: {_t('interval', locale)}",
                showlegend=False,
            )
        )
        figure.add_trace(
            go.Scatter(
                x=days,
                y=[point["absolute_diff"] for point in points],
                mode="lines+markers",
                line={"color": color},
                name=str(variant),
            )
        )
    figure.add_hline(y=0, line={"dash": "dot", "width": 1})
    apply_layout(
        figure,
        f"{name}: {_t('cumulative', locale)}",
        _t("day", locale),
        _t("difference", locale),
    )
    return _json(figure)


def daily(metric: dict[str, Any], *, name: str, locale: str) -> dict[str, Any] | None:
    found = metric.get("dynamics") or {}
    if "daily" not in found:
        return None
    figure = go.Figure()
    for index, (group, values) in enumerate(found["daily"].items()):
        figure.add_trace(
            go.Scatter(
                x=found["days"],
                y=values,
                mode="lines+markers",
                line={"color": group_color(index)},
                name=str(group),
            )
        )
    apply_layout(figure, f"{name}: {_t('daily', locale)}", _t("day", locale), _t("value", locale))
    return _json(figure)


def distribution(metric: dict[str, Any], *, name: str, locale: str) -> dict[str, Any] | None:
    """Доля единиц группы по корзинам: группы разного размера сравнимы."""
    found = metric.get("distribution")
    if not found:
        return None
    edges = found["edges"]
    centers = [(left + right) / 2 for left, right in itertools.pairwise(edges)]
    width = edges[1] - edges[0]
    figure = go.Figure()
    for index, (group, counts) in enumerate(found["counts"].items()):
        total = sum(counts) + found["below"][group] + found["above"][group]
        figure.add_trace(
            go.Bar(
                x=centers,
                y=[count / total if total else 0 for count in counts],
                width=width,
                marker={"color": group_color(index)},
                opacity=0.55,
                name=str(group),
            )
        )
    figure.update_layout(barmode="overlay")
    apply_layout(
        figure, f"{name}: {_t('distribution', locale)}", _t("value", locale), _t("share", locale)
    )
    return _json(figure)


def segments(report: dict[str, Any], *, locale: str) -> dict[str, Any] | None:
    rows = [
        {
            "metric": str(item["value"]),
            "estimate": item["absolute_diff"],
            "ci_low": item["ci_low"],
            "ci_high": item["ci_high"],
            "significant": bool(item.get("significant")),
        }
        for item in report.get("effects") or ()
        if item.get("absolute_diff") is not None
        and item.get("ci_low") is not None
        and item.get("ci_high") is not None
    ]
    if not rows:
        return None
    title = f"{_t('segments', locale)}: {report['segment']} ({report['variant']})"
    return _json(plot_confidence_interval(rows, title=title))
